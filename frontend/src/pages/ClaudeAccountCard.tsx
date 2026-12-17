import { useState } from "react";
import { accountApi, type ClaudeAccountCheck, type ClaudeAccountMode } from "../api";
import { Badge, Button, Card } from "../components";
import { useAsync } from "../useAsync";

const input = "h-8 rounded-md border border-zinc-300 bg-white px-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

const MODES: { mode: ClaudeAccountMode; label: string; help: string }[] = [
  { mode: "personal", label: "개인 계정", help: "저장한 개인 계정 토큰으로 실행합니다." },
  { mode: "team", label: "Team 계정", help: "저장한 Team 계정 토큰으로 실행합니다." },
  { mode: "cli", label: "CLI 로그인 따라가기", help: "이 PC의 Claude Code 로그인을 그대로 씁니다. VS Code·터미널에서 로그인을 바꾸면 같이 바뀝니다." },
];

/** WorkPlace가 작업을 실행할 Claude 계정. 바꾸면 다음 실행부터 바로 적용된다 (다시 시작할 필요 없음). */
export default function ClaudeAccountCard() {
  const acc = useAsync(() => accountApi.get(), []);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [check, setCheck] = useState<ClaudeAccountCheck | null>(null);
  const [showGuide, setShowGuide] = useState(false);

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    setCheck(null);
    try {
      await fn();
      acc.reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    setBusy(true);
    setError(null);
    try {
      setCheck(await accountApi.verify());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const data = acc.data;
  return (
    <Card
      title="Claude 실행 계정"
      action={data && <Badge tone={data.mode === "cli" ? "zinc" : "blue"}>지금: {data.label}</Badge>}
    >
      {!data ? (
        <p className="text-xs text-zinc-500">{acc.error ?? "불러오는 중…"}</p>
      ) : (
        <div className="space-y-3 text-xs">
          <p className="text-zinc-600 dark:text-zinc-400">
            작업 실행과 사용 한도 확인에 쓸 계정입니다. 바꾸면 <b>다음 실행부터 바로</b> 적용되고, 이미 실행 중인 작업은 원래 계정으로 끝까지 갑니다.
          </p>

          <div className="space-y-1.5">
            {MODES.map(({ mode, label, help }) => {
              const token = mode === "cli" ? null : data.tokens[mode];
              const disabled = busy || (token != null && !token.saved);
              return (
                <label key={mode} className={`flex items-start gap-2 ${disabled && data.mode !== mode ? "opacity-60" : ""}`}>
                  <input
                    type="radio"
                    name="claude-account"
                    className="mt-0.5"
                    checked={data.mode === mode}
                    disabled={disabled}
                    onChange={() => act(() => accountApi.setMode(mode))}
                  />
                  <span>
                    <span className="font-medium">{label}</span>
                    {token && (token.saved ? <span className="ml-1 font-mono text-zinc-500">토큰 {token.hint}</span> : <span className="ml-1 text-amber-700 dark:text-amber-400">토큰 없음</span>)}
                    <span className="block text-zinc-500">{help}</span>
                  </span>
                </label>
              );
            })}
          </div>

          <div className="space-y-1.5 border-t border-zinc-200 pt-2 dark:border-zinc-800">
            {(["personal", "team"] as const).map((name) => (
              <div key={name} className="flex flex-wrap items-center gap-1.5">
                <span className="w-16">{name === "personal" ? "개인" : "Team"} 토큰</span>
                <input
                  type="password"
                  autoComplete="off"
                  value={drafts[name] ?? ""}
                  onChange={(e) => setDrafts({ ...drafts, [name]: e.target.value })}
                  placeholder={data.tokens[name].saved ? `저장됨 (${data.tokens[name].hint}) · 바꾸려면 새 토큰 붙여 넣기` : "sk-ant-oat01-…"}
                  className={`${input} h-7 min-w-0 flex-1 text-xs`}
                />
                <Button
                  disabled={busy || !(drafts[name] ?? "").trim()}
                  onClick={() => act(async () => {
                    await accountApi.saveToken(name, drafts[name]);
                    setDrafts({ ...drafts, [name]: "" });
                  })}
                >
                  저장
                </Button>
                {data.tokens[name].saved && data.mode !== name && (
                  <Button disabled={busy} onClick={() => act(() => accountApi.saveToken(name, ""))}>
                    삭제
                  </Button>
                )}
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={busy} onClick={verify}>
              어느 계정으로 실행되는지 확인
            </Button>
            {check && (
              <span>
                {check.logged_in && check.auth_method === "oauth_token" ? (
                  <>
                    <Badge tone="green">저장한 토큰으로 로그인됨</Badge>{" "}
                    <span className="text-zinc-500">토큰은 요금제·조직을 알려 주지 않습니다. 홈의 사용 한도 [지금 확인]으로 동작을 확인하세요.</span>
                  </>
                ) : check.logged_in ? (
                  <>
                    <Badge tone="green">{check.subscription ?? "로그인됨"}</Badge>{" "}
                    {check.org_name ?? check.org_id ?? ""} {check.auth_method && <span className="text-zinc-500">({check.auth_method})</span>}
                  </>
                ) : (
                  <Badge tone="red">로그인 안 됨</Badge>
                )}
              </span>
            )}
            <button onClick={() => setShowGuide(!showGuide)} className="ml-auto text-blue-600 hover:underline dark:text-blue-400">
              {showGuide ? "안내 닫기" : "토큰 받는 방법"}
            </button>
          </div>
          {showGuide && (
            <ol className="list-decimal space-y-0.5 pl-5 text-zinc-600 dark:text-zinc-400">
              <li>
                터미널에서 <code className="font-mono">claude setup-token</code> 실행
              </li>
              <li>열리는 브라우저에서 토큰을 만들 계정(개인 또는 Team 조직)으로 로그인</li>
              <li>
                터미널 마지막에 나오는 <code className="font-mono">sk-ant-oat01-…</code> 값을 위 칸에 붙여 넣고 저장 (약 1년 유효)
              </li>
              <li>토큰은 비밀번호처럼 다루세요. 이 화면에는 끝 4자리만 보입니다</li>
            </ol>
          )}
          {error && <p className="text-red-600 dark:text-red-400">{error}</p>}
        </div>
      )}
    </Card>
  );
}
