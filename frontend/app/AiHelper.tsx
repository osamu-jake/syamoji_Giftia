// app/AiHelper.tsx — 贈る相手のことを文で書くと、AI がタグと予算を選んでくれる欄（fork での試作。docs/proposals/ai-interpret.md）
// AI が選ぶのは「条件」だけ。選んだ条件は、下のタグ欄・予算欄に入り、そのまま今までの検索で商品を探す。
// 条件は画面に見えるので、利用者は自分で直してから、もう一度検索できる。
"use client";

import { useState } from "react";
import { interpretText, type Interpretation } from "@/lib/api";

// 書ける文の長さ（API 側の MAX_TEXT と同じ）
export const MAX_TEXT = 200;

type Props = {
  onResult: (r: Interpretation) => void; // AI が条件を選んだら、親（page.tsx）に渡す
};

export default function AiHelper({ onResult }: Props) {
  const [text, setText] = useState("");         // 書いた文
  const [busy, setBusy] = useState(false);      // AI の答えを待っている間は true
  const [error, setError] = useState("");       // うまくいかなかったときの文
  const [reason, setReason] = useState("");     // AI がそう選んだ理由

  async function onAsk() {
    setBusy(true);
    setError("");
    setReason("");
    try {
      const r = await interpretText(text);
      setReason(r.reason);
      onResult(r);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ai-helper">
      <label className="ai-label" htmlFor="ai-text">贈る相手のことを書くと、AI がタイプと予算を選びます（試作）</label>
      <div className="ai-row">
        <textarea
          id="ai-text"
          className="ai-text"
          value={text}
          maxLength={MAX_TEXT}
          rows={2}
          onChange={(e) => setText(e.target.value)}
          placeholder="例：コーヒーにうるさくて、家で過ごすのが好きな友人。5,000円くらい"
        />
        <button type="button" onClick={onAsk} disabled={busy || !text.trim()}>
          {busy ? "考えています…" : "AI に選んでもらう"}
        </button>
      </div>
      <span className="ai-note">
        {text.length}/{MAX_TEXT}文字。書いた文は AI（OpenAI 社）に送られます。名前や連絡先は書かないでください。
      </span>
      {reason && <p className="ai-reason">AI が選んだ理由：{reason}</p>}
      {error && <p className="ai-error">{error}</p>}
    </div>
  );
}
