# test_interpret.py — /api/interpret（相手のことを書いた文 → 検索の条件）のテスト
#
# 本物の AI（OpenAI）も DB も呼ばない。代わりに「偽の AI」「偽の fetch_all」を使い、
#   ・書かれた文の確かめ（空・長すぎ・連絡先）で、DB にも AI にもつながずに止まるか
#   ・AI の答えを、そのまま信じずに整えるか（知らないタグ・3個目のタグ・予算の丸め・逆の予算）
#   ・AI が失敗・拒否したときに、画面に出せる文とステータスを返すか
#   ・1日の上限回数で止まるか
# を、画面から呼ばれたとき（HTTP）と同じ形で確かめる。
#
# 実行（backend/ で）：python -m unittest discover -s tests -v

import json
import os
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402  （openai のエラーを作るのに使う）
import openai  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import interpret as ai  # noqa: E402
import main  # noqa: E402

TAGS = [
    {"tagid": "T0001", "tag_name": "ちょっと変わったものが好き", "definition": "個性的なものが好き"},
    {"tagid": "T0002", "tag_name": "おしゃれな物や部屋づくりにこだわる", "definition": "デザインを重視"},
    {"tagid": "T0003", "tag_name": "味や品質を探求するのが好き", "definition": "味にこだわる"},
    {"tagid": "T0004", "tag_name": "家でくつろぐ時間が好き", "definition": "家でゆっくり"},
    {"tagid": "T0005", "tag_name": "定番で安心なものがいい", "definition": "定番が安心"},
]
ENV = {"OPENAI_API_KEY": "dummy-key-for-test", "OPENAI_MODEL": "test-model", "INTERPRET_DAILY_LIMIT": "100"}


class FakeAI:
    """偽の AI（OpenAI の client の形をまねる）。answer を JSON の文にして返す。
    error を入れると、その例外を起こす。refusal を入れると「答えなかった」ことにする。呼ばれたときの引数は calls に残す"""

    def __init__(self, answer=None, error=None, refusal=None):
        self.calls = []
        self.answer, self.error, self.refusal = answer, error, refusal
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        # answer が文字ならそのまま（こわれた答えのテスト用）、dict なら JSON の文にする
        text = self.answer if isinstance(self.answer, str) else json.dumps(self.answer, ensure_ascii=False)
        message = SimpleNamespace(content=None if self.refusal else text, refusal=self.refusal)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])


def api_error(cls, status):
    """openai のエラー（例：RateLimitError）を、テスト用に作る"""
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    return cls("error", response=httpx.Response(status, request=req), body=None)


class InterpretApiTest(unittest.TestCase):
    """HTTP で /api/interpret を呼ぶテスト（画面から呼ばれたときと同じ形）"""

    def setUp(self):
        ai._count.update(day=None, n=0)  # 1日の回数をテストごとに0に戻す
        self.db_calls = []
        self.fake = FakeAI(answer={"tag_ids": ["T0003", "T0004"], "price_min": 4000, "price_max": 6000,
                                   "reason": "「コーヒーにうるさい」「家で過ごす」から選びました。"})
        patches = [
            patch.object(main, "fetch_all", self._fake_fetch),
            patch.object(ai.openai, "AsyncOpenAI", lambda **kw: self.fake),
            patch.dict(os.environ, ENV),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(main.app)

    def _fake_fetch(self, query, params=(), conn=None):
        self.db_calls.append(query)
        return TAGS

    def post(self, text):
        # 画面と同じく、文をそのまま本文に入れて送る（Content-Type は text/plain）
        return self.client.post("/api/interpret", content=text.encode("utf-8"),
                                headers={"Content-Type": "text/plain;charset=UTF-8"})

    # ── 正常系 ──────────────────────────────
    def test_returns_conditions_for_search(self):
        res = self.post("コーヒーにうるさくて、家で過ごすのが好きな友人。5,000円くらい")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {
            "scene": "誕生日",
            "tag_ids": ["T0003", "T0004"],
            "tag_names": ["味や品質を探求するのが好き", "家でくつろぐ時間が好き"],
            "price_min": 4000,
            "price_max": 6000,
            "reason": "「コーヒーにうるさい」「家で過ごす」から選びました。",
        })

    def test_sends_only_text_and_tags_to_ai(self):
        """AI に送るのは、書いた文とタグの一覧だけ（DB は tag_id を読むだけ）。モデルは OPENAI_MODEL"""
        self.post("コーヒーが好きな友人")
        sent = self.fake.calls[0]
        self.assertEqual(sent["model"], "test-model")
        system, user = sent["messages"]
        self.assertEqual(system["role"], "system")
        self.assertIn("T0001：ちょっと変わったものが好き", system["content"])
        self.assertEqual(user["role"], "user")
        self.assertIn("コーヒーが好きな友人", user["content"])
        schema = sent["response_format"]["json_schema"]
        self.assertTrue(schema["strict"])
        self.assertEqual(schema["schema"]["properties"]["tag_ids"]["items"]["enum"],
                         ["T0001", "T0002", "T0003", "T0004", "T0005"])
        self.assertEqual(len(self.db_calls), 1)
        self.assertTrue(self.db_calls[0].startswith("SELECT tagid, tag_name, definition FROM tag_id"))

    # ── AI の答えを整える ──────────────────────
    def test_drops_unknown_and_extra_tags(self):
        self.fake.answer = {"tag_ids": ["T0002", "T9999", "T0002", "T0001", "T0005"], "price_min": 0,
                            "price_max": 0, "reason": "x"}
        body = self.post("おしゃれで変わったものが好き").json()
        self.assertEqual(body["tag_ids"], ["T0002", "T0001"])  # 知らないタグ・重複を外し、2個まで
        self.assertEqual((body["price_min"], body["price_max"]), (None, None))  # 0 は「指定なし」

    def test_rounds_and_orders_budget(self):
        self.fake.answer = {"tag_ids": [], "price_min": 7240, "price_max": 2800, "reason": "x"}
        body = self.post("予算は3千〜7千円").json()
        self.assertEqual((body["price_min"], body["price_max"]), (3000, 7000))  # 500円単位に丸め、逆なら入れ替える

    def test_budget_is_kept_inside_slider(self):
        self.fake.answer = {"tag_ids": [], "price_min": 100, "price_max": 99999, "reason": "x"}
        body = self.post("なんでもいい").json()
        self.assertEqual((body["price_min"], body["price_max"]), (500, 15000))

    def test_reason_is_cut_to_max_length(self):
        self.fake.answer = {"tag_ids": [], "price_min": 0, "price_max": 0, "reason": "あ" * 300}
        self.assertEqual(len(self.post("友人").json()["reason"]), ai.MAX_REASON)

    # ── 書いた文の確かめ（DB にも AI にもつながない）────────
    def test_rejects_bad_text_before_db_and_ai(self):
        cases = {
            "": "書いてください",
            "   ": "書いてください",
            "あ" * (ai.MAX_TEXT + 1): "200文字以内",
            "連絡は taro@example.com まで": "メールアドレスや電話番号",
            "電話は 090-1234-5678": "メールアドレスや電話番号",
        }
        for text, words in cases.items():
            with self.subTest(text=text[:20]):
                res = self.post(text)
                self.assertEqual(res.status_code, 400)
                self.assertIn(words, res.json()["detail"])
        self.assertEqual(self.db_calls, [])
        self.assertEqual(self.fake.calls, [])

    def test_accepts_exactly_max_length(self):
        self.assertEqual(self.post("あ" * ai.MAX_TEXT).status_code, 200)

    # ── AI が使えない・失敗したとき ──────────────
    def test_without_api_key_or_model(self):
        for missing in ["OPENAI_API_KEY", "OPENAI_MODEL"]:
            with self.subTest(missing=missing), patch.dict(os.environ, {missing: ""}):
                res = self.post("友人")
                self.assertEqual(res.status_code, 503)
                self.assertIn(missing, res.json()["detail"])
        self.assertEqual(self.fake.calls, [])

    def test_ai_errors_become_messages(self):
        cases = [
            (openai.APIConnectionError(request=httpx.Request("POST", "https://api.openai.com")), 503, "つながりません"),
            (api_error(openai.RateLimitError, 429), 503, "混み合って"),
            (api_error(openai.AuthenticationError, 401), 503, "API キー"),
            (api_error(openai.NotFoundError, 404), 503, "OPENAI_MODEL"),
            (api_error(openai.InternalServerError, 500), 502, "エラーが返りました"),
        ]
        for error, status, words in cases:
            with self.subTest(error=type(error).__name__):
                self.fake.error = error
                res = self.post("友人")
                self.assertEqual(res.status_code, status)
                self.assertIn(words, res.json()["detail"])
                self.assertNotIn("dummy-key", res.text)  # 応答に秘密を出さない

    def test_refusal(self):
        self.fake.refusal = "I can't help with that."
        res = self.post("友人")
        self.assertEqual(res.status_code, 422)

    def test_unreadable_answer_from_ai(self):
        for raw in ["{こわれた", "null", "[1, 2]"]:  # JSON でない／JSON だが形が違う
            with self.subTest(raw=raw):
                self.fake.answer = raw
                res = self.post("友人")
                self.assertEqual(res.status_code, 502)
                self.assertIn("読み取れません", res.json()["detail"])

    # ── 1日の上限 ─────────────────────────
    def test_daily_limit(self):
        with patch.dict(os.environ, {"INTERPRET_DAILY_LIMIT": "2"}):
            codes = [self.post("友人").status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual(len(self.fake.calls), 2)  # 3回目は AI を呼ばない

    def test_daily_limit_resets_next_day(self):
        with patch.dict(os.environ, {"INTERPRET_DAILY_LIMIT": "1"}):
            ai.take_one_call(date(2026, 11, 29))
            with self.assertRaises(ai.InterpretError):
                ai.take_one_call(date(2026, 11, 29))
            ai.take_one_call(date(2026, 11, 30))  # 次の日はまた呼べる


if __name__ == "__main__":
    unittest.main()
