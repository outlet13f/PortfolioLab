import React, { useEffect, useId, useRef, useState } from 'react';
import { Check, Copy, Download, Laptop, RefreshCw, Terminal, Unplug } from 'lucide-react';
import type {
  AIDesignResponse,
  AIPromptResponse,
  LocalhostBridgeHealth,
  PairedBridge,
} from './types';

// Document-wide copy handler per `modern-web-guidance: copy-button`
const copyTimers = new WeakMap<HTMLElement, number>();
let lastCopyAnnouncement = '';
let copyListenerInstalled = false;

function legacyCopyText(text: string): boolean {
  const previousFocus = document.activeElement as HTMLElement | null;
  const field = Object.assign(document.createElement('textarea'), { value: text });
  field.setAttribute('readonly', '');
  field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0';
  document.body.append(field);
  field.select();
  try {
    return document.execCommand('copy');
  } finally {
    field.remove();
    previousFocus?.focus({ preventScroll: true });
  }
}

function reportCopyStatus(button: HTMLElement, ok: boolean) {
  const tip = button.nextElementSibling as HTMLElement | null;
  const prevTimer = copyTimers.get(button);
  if (prevTimer) window.clearTimeout(prevTimer);

  button.removeAttribute('data-copied');
  button.removeAttribute('data-failed');

  let message = ok ? '복사됨' : '복사 실패';
  if (message === lastCopyAnnouncement) message += '\u00A0';
  lastCopyAnnouncement = message;

  if (tip) tip.textContent = '';
  void button.offsetWidth;
  button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
  if (tip) {
    window.requestAnimationFrame(() => {
      tip.textContent = message;
    });
  }

  const nextTimer = window.setTimeout(() => {
    button.removeAttribute('data-copied');
    button.removeAttribute('data-failed');
    if (tip) tip.textContent = '';
  }, 2000);
  copyTimers.set(button, nextTimer);
}

async function executeCopyCommand(button: HTMLElement, target: HTMLElement) {
  const text =
    target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement
      ? target.value
      : target.innerText.trim();
  if (!text) return;
  try {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      if (!legacyCopyText(text)) throw new Error('Copy failed');
    }
    reportCopyStatus(button, true);
  } catch {
    reportCopyStatus(button, false);
  }
}

export function ensureCopyCommandListener() {
  if (copyListenerInstalled || typeof window === 'undefined') return;
  copyListenerInstalled = true;

  if ('CommandEvent' in window) {
    document.addEventListener(
      'command',
      (event: Event) => {
        const cmdEvt = event as Event & { command?: string; source?: HTMLElement };
        if (cmdEvt.command?.startsWith('--copy') && cmdEvt.source && cmdEvt.target instanceof HTMLElement) {
          void executeCopyCommand(cmdEvt.source, cmdEvt.target);
        }
      },
      true,
    );
  } else {
    document.addEventListener('click', (event: MouseEvent) => {
      if (event.defaultPrevented || !(event.target instanceof Element)) return;
      const button = event.target.closest<HTMLElement>('button[command^="--copy"]');
      if (!button) return;
      const targetId = button.getAttribute('commandfor');
      const target = targetId ? document.getElementById(targetId) : null;
      if (target) void executeCopyCommand(button, target);
    });
  }
}

export function useDialogLightDismiss(dialogRef: React.RefObject<HTMLDialogElement | null>) {
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (!('closedBy' in HTMLDialogElement.prototype)) {
      const isOutside = (e: PointerEvent) => {
        if (e.target !== dialog) return false;
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      let pressedOutside = false;
      const onDown = (e: PointerEvent) => {
        pressedOutside = isOutside(e);
      };
      const onUp = (e: PointerEvent) => {
        if (pressedOutside && isOutside(e)) dialog.close();
      };
      dialog.addEventListener('pointerdown', onDown);
      dialog.addEventListener('pointerup', onUp);
      return () => {
        dialog.removeEventListener('pointerdown', onDown);
        dialog.removeEventListener('pointerup', onUp);
      };
    }
  }, [dialogRef]);
}

export function CopyButton({ targetId, label }: { targetId: string; label: string }) {
  return (
    <span className="copy-wrap">
      <button
        type="button"
        className="btn btn-sm copy-button"
        {...({ command: '--copy', commandfor: targetId } as Record<string, string>)}
      >
        <Copy size={14} className="copy-icon-default" aria-hidden="true" />
        <Check size={14} className="copy-icon-ok" aria-hidden="true" />
        <span>{label}</span>
      </button>
      <span className="copy-tip" role="status" />
    </span>
  );
}

export interface ClientCliModalProps {
  dialogRef: React.RefObject<HTMLDialogElement>;
  initialTab: 'bridge' | 'paste';
  localBridge: LocalhostBridgeHealth | null;
  pairedBridge: PairedBridge | null;
  /** Shown while the PC is asked to approve this browser */
  pairingNumber: string | null;
  bridgeChecking: boolean;
  onProbeLocalhost: () => Promise<void>;
  onConnectPairingCode: (code: string) => Promise<void>;
  onRefreshPairing: () => void;
  onDisconnectPairing: () => void;
  promptBundle: AIPromptResponse | null;
  promptLoading: boolean;
  onRefreshPrompt: () => Promise<void>;
  onSubmitRawCliOutput: (rawOutput: string, providerLabel: string) => Promise<AIDesignResponse>;
}

// Outside the component so that it runs once per appearance, not on every render
function scrollToCenter(el: HTMLElement | null) {
  el?.scrollIntoView({ block: 'center' });
}

export function ClientCliModal({
  dialogRef,
  initialTab,
  localBridge,
  pairedBridge,
  pairingNumber,
  bridgeChecking,
  onProbeLocalhost,
  onConnectPairingCode,
  onRefreshPairing,
  onDisconnectPairing,
  promptBundle,
  promptLoading,
  onRefreshPrompt,
  onSubmitRawCliOutput,
}: ClientCliModalProps) {
  const uid = useId();
  const [tab, setTab] = useState<'bridge' | 'paste'>(initialTab);
  const [osChoice, setOsChoice] = useState<'unix' | 'win'>('unix');
  const [cliChoice, setCliChoice] = useState<'gemini' | 'claude' | 'prompt'>('gemini');

  const [codeInput, setCodeInput] = useState('');
  const [pairError, setPairError] = useState('');

  const [rawJsonInput, setRawJsonInput] = useState('');
  const [pasteError, setPasteError] = useState('');
  const [pasteSubmitting, setPasteSubmitting] = useState(false);

  const codeFieldRef = useRef<HTMLInputElement | null>(null);
  const rawJsonRef = useRef<HTMLTextAreaElement | null>(null);

  useDialogLightDismiss(dialogRef);

  useEffect(() => {
    ensureCopyCommandListener();
  }, []);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    if (
      typeof navigator !== 'undefined' &&
      /Win/i.test(navigator.userAgent || '')
    ) {
      setOsChoice('win');
    }
  }, []);

  const serverOrigin = typeof window !== 'undefined' ? window.location.origin : '';
  const unixBridgeCmd = `curl -fsSL ${serverOrigin}/bridge.py | python3`;
  const winBridgeCmd = `irm ${serverOrigin}/bridge.py -OutFile portfoliolab_bridge.py; python portfoliolab_bridge.py`;

  const activeTerminalSnippet = (() => {
    if (!promptBundle) return '설계 프롬프트를 준비하는 중입니다...';
    if (cliChoice === 'prompt') return promptBundle.prompt;
    if (osChoice === 'win') {
      return cliChoice === 'gemini' ? promptBundle.ps_gemini_cmd : promptBundle.ps_claude_cmd;
    }
    return cliChoice === 'gemini' ? promptBundle.bash_gemini_cmd : promptBundle.bash_claude_cmd;
  })();

  const handlePairSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = codeInput.trim().toUpperCase();
    if (cleaned.length < 10) {
      setPairError('터미널에 출력된 연결 코드 10자리를 입력해 주세요.');
      codeFieldRef.current?.focus();
      return;
    }
    setPairError('');
    try {
      await onConnectPairingCode(cleaned);
      setCodeInput('');
    } catch (err) {
      setPairError(err instanceof Error ? err.message : '페어링 연결에 실패했습니다.');
      codeFieldRef.current?.focus();
    }
  };

  const handlePasteSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = rawJsonInput.trim();
    if (!trimmed) {
      setPasteError('내 PC 터미널에서 출력된 JSON 응답을 붙여넣어 주세요.');
      rawJsonRef.current?.focus();
      return;
    }
    setPasteError('');
    setPasteSubmitting(true);
    const label =
      cliChoice === 'gemini'
        ? '내 PC Gemini CLI (터미널 붙여넣기)'
        : cliChoice === 'claude'
          ? '내 PC Claude CLI (터미널 붙여넣기)'
          : '내 PC CLI (직접 붙여넣기)';
    try {
      await onSubmitRawCliOutput(trimmed, label);
      setRawJsonInput('');
      dialogRef.current?.close();
    } catch (err) {
      setPasteError(err instanceof Error ? err.message : 'JSON 응답 해석에 실패했습니다.');
      rawJsonRef.current?.focus();
    } finally {
      setPasteSubmitting(false);
    }
  };

  const bridgeCmdId = `${uid}-bridge-cmd`;
  const manualCmdId = `${uid}-manual-cmd`;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog"
      aria-labelledby={`${uid}-dlg-title`}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="card-title">
        <h1 id={`${uid}-dlg-title`} style={{ margin: 0, fontSize: '1.15rem', display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
          <Laptop size={20} color="#1d4ed8" aria-hidden="true" />
          내 PC의 AI CLI(Gemini · Claude) 연결하기
        </h1>
        <button type="button" className="btn btn-sm" onClick={() => dialogRef.current?.close()}>
          닫기
        </button>
      </div>

      <p style={{ margin: '0 0 0.85rem', fontSize: '0.86rem', color: 'var(--text-muted)' }}>
        서버에 API 키가 없어도 접속자 본인 PC의 <strong>Gemini CLI</strong>(<code>gemini</code>) ·{' '}
        <strong>Claude CLI</strong>(<code>claude</code>)로 포트폴리오를 설계하고, 내 PC 전용{' '}
        <strong>토스증권 Open API</strong>(<code>~/.portfoliolab/toss.json</code>)로 잔고 동기화 및 리밸런싱 주문을 안전하게 실행합니다.
      </p>

      <fieldset className="radio-fieldset">
        <legend>연동 방식 선택</legend>
        <div className="radio-group">
          <label className="radio-item">
            <input
              type="radio"
              name="cli_connect_mode"
              value="bridge"
              checked={tab === 'bridge'}
              onChange={() => setTab('bridge')}
            />
            1. 무설치 브리지 자동 연동 (추천 · 웹에서 원클릭 호출)
          </label>
          <label className="radio-item">
            <input
              type="radio"
              name="cli_connect_mode"
              value="paste"
              checked={tab === 'paste'}
              onChange={() => {
                setTab('paste');
                if (!promptBundle && !promptLoading) {
                  void onRefreshPrompt();
                }
              }}
            />
            2. 터미널 명령어 복사 · 결과 붙여넣기 (상시 실행 불필요)
          </label>
        </div>
      </fieldset>

      {tab === 'bridge' ? (
        <div>
          {/* Live Status Banner */}
          <div className={`cli-connect-box ${localBridge || pairedBridge?.online ? 'is-connected' : ''}`}>
            {localBridge ? (
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
                <div>
                  <strong className="text-pos">● 내 PC 로컬 브리지 자동 감지됨 ({localBridge.platform})</strong>
                  <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginBlockStart: '0.2rem' }}>
                    Gemini CLI: <strong>{localBridge.ai_providers.gemini?.available ? '사용 가능' : '미감지'}</strong> ·{' '}
                    Claude CLI: <strong>{localBridge.ai_providers.claude?.available ? '사용 가능' : '미감지'}</strong> ·{' '}
                    토스증권 API: <strong>{localBridge.toss?.configured ? `설정됨 (${localBridge.toss.client_id_hint})` : '미설정'}</strong>
                  </div>
                </div>
                <button type="button" className="btn btn-sm" onClick={() => void onProbeLocalhost()} disabled={bridgeChecking}>
                  <RefreshCw size={14} aria-hidden="true" /> 상태 새로고침
                </button>
              </div>
            ) : pairedBridge?.online ? (
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
                <div>
                  <strong className="text-pos">
                    ● 내 PC 페어링 연결됨 (코드: {pairedBridge.code} · {pairedBridge.platform})
                  </strong>
                  <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginBlockStart: '0.2rem' }}>
                    Gemini CLI: <strong>{pairedBridge.ai_providers.gemini?.available ? '사용 가능' : '미감지'}</strong> ·{' '}
                    Claude CLI: <strong>{pairedBridge.ai_providers.claude?.available ? '사용 가능' : '미감지'}</strong> ·{' '}
                    토스증권 API: <strong>{pairedBridge.toss?.configured ? `설정됨 (${pairedBridge.toss.client_id_hint})` : '미설정'}</strong>
                  </div>
                </div>
                <div className="btn-group">
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={onRefreshPairing}
                    disabled={bridgeChecking}
                  >
                    <RefreshCw size={14} aria-hidden="true" /> 확인
                  </button>
                  <button type="button" className="btn btn-sm" onClick={onDisconnectPairing}>
                    <Unplug size={14} aria-hidden="true" /> 연결 해제
                  </button>
                </div>
              </div>
            ) : (
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
                <span style={{ fontSize: '0.86rem' }}>
                  아직 연결된 내 PC 브리지가 없습니다. 아래 1단계 명령어를 내 PC 터미널에서 실행해 주세요.
                </span>
                <button type="button" className="btn btn-sm" onClick={() => void onProbeLocalhost()} disabled={bridgeChecking}>
                  <RefreshCw size={14} aria-hidden="true" /> 127.0.0.1 자동 감지 재시도
                </button>
              </div>
            )}
          </div>

          {/* Step 1: Run zero-install one-liner */}
          <div className="card" style={{ marginBlockEnd: '0.9rem', padding: '0.95rem' }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', marginBlockEnd: '0.5rem' }}>
              <strong style={{ fontSize: '0.92rem' }}>1단계. 내 PC 터미널에서 브리지 스크립트 실행 (패키지 설치 불필요 · Python 기본 내장만 사용)</strong>
              <a className="btn btn-sm" href="/bridge.py?download=1" download="portfoliolab_bridge.py">
                <Download size={14} aria-hidden="true" /> bridge.py 파일 다운로드
              </a>
            </div>

            <fieldset className="radio-fieldset" style={{ marginBlockEnd: '0.6rem' }}>
              <legend>내 PC 운영체제</legend>
              <div className="radio-group">
                <label className="radio-item">
                  <input
                    type="radio"
                    name="bridge_os"
                    value="unix"
                    checked={osChoice === 'unix'}
                    onChange={() => setOsChoice('unix')}
                  />
                  macOS / Linux (터미널)
                </label>
                <label className="radio-item">
                  <input
                    type="radio"
                    name="bridge_os"
                    value="win"
                    checked={osChoice === 'win'}
                    onChange={() => setOsChoice('win')}
                  />
                  Windows (PowerShell)
                </label>
              </div>
            </fieldset>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
              <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                실행 중에는 도구 호출이 차단된 읽기 전용 프롬프트만 로컬 CLI로 전달됩니다.
              </span>
              <CopyButton targetId={bridgeCmdId} label="브리지 실행 명령어 복사" />
            </div>
            <pre className="code-snippet-box">
              <code id={bridgeCmdId}>{osChoice === 'unix' ? unixBridgeCmd : winBridgeCmd}</code>
            </pre>
          </div>

          {/* Step 2: Pairing code form (Safari / strict browser fallback) */}
          <div className="card" style={{ padding: '0.95rem' }}>
            <h2 id={`${uid}-pair-heading`} style={{ margin: '0 0 0.35rem', fontSize: '0.92rem' }}>
              2단계. 자동 감지가 안 될 때 — 터미널의 연결 코드로 연결 (Safari · 보안 브라우저 호환)
            </h2>
            <p id={`${uid}-pair-help`} style={{ margin: '0 0 0.7rem', fontSize: '0.81rem', color: 'var(--text-muted)' }}>
              Chrome·Edge는 1단계 실행 직후 자동으로 감지됩니다. Safari나 로컬 네트워크 접근이 차단된 브라우저에서는 터미널에 표시된
              연결 코드(예: <code>A7K9M2XQ4T</code>)를 직접 입력한 뒤, 터미널에서 <code>yes</code>로 승인하세요. 남이 보내 준 코드는 입력하지 마세요.
            </p>

            <form action="/api/cli-bridge/status" method="GET" aria-labelledby={`${uid}-pair-heading`} onSubmit={handlePairSubmit}>
              <div className="field" style={{ marginBlockEnd: '0.6rem' }}>
                <label htmlFor={`${uid}-pair-code`}>페어링 연결 코드 (10자리 영문·숫자)</label>
                <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', gap: '0.5rem', alignItems: 'start' }}>
                  <input
                    ref={codeFieldRef}
                    id={`${uid}-pair-code`}
                    name="pairing_code"
                    type="text"
                    maxLength={12}
                    placeholder="예: A7K9M2XQ4T"
                    autoCorrect="off"
                    autoCapitalize="characters"
                    spellCheck={false}
                    enterKeyHint="done"
                    aria-invalid={pairError ? 'true' : undefined}
                    aria-describedby={pairError ? `${uid}-pair-err ${uid}-pair-help` : `${uid}-pair-help`}
                    value={codeInput}
                    onChange={(e) => {
                      setCodeInput(e.target.value.toUpperCase());
                      if (pairError) setPairError('');
                    }}
                  />
                  <button type="submit" className="btn btn-primary" style={{ minBlockSize: '44px' }} disabled={bridgeChecking}>
                    {pairingNumber ? '승인 대기 중...' : bridgeChecking ? '연결 확인 중...' : '페어링 연결'}
                  </button>
                </div>
                <div role="status">
                  {pairingNumber && (
                    <div
                      ref={scrollToCenter}
                      className="cli-connect-box"
                      style={{ marginBlockStart: '0.6rem' }}
                    >
                      확인 번호 <strong style={{ fontSize: '1.3rem', letterSpacing: '0.15em' }}>{pairingNumber}</strong>
                      <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>
                        내 PC 터미널에 같은 번호가 보이면 90초 안에 <code>yes</code>를 입력하세요. 번호가 다르거나 터미널에 아무것도 뜨지 않으면
                        내 PC가 아니니 연결하지 마세요.
                      </div>
                    </div>
                  )}
                </div>
                {pairError && (
                  <span id={`${uid}-pair-err`} role="alert" style={{ fontSize: '0.81rem', color: 'var(--negative)', fontWeight: 600 }}>
                    {pairError}
                  </span>
                )}
              </div>
            </form>
          </div>
        </div>
      ) : (
        <div>
          <div className="card" style={{ marginBlockEnd: '0.9rem', padding: '0.95rem' }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', marginBlockEnd: '0.55rem' }}>
              <strong style={{ fontSize: '0.92rem' }}>
                <Terminal size={15} style={{ verticalAlign: 'text-bottom', marginInlineEnd: '0.3rem' }} aria-hidden="true" />
                1단계. 현재 투자 성향·대화 조건이 담긴 CLI 명령어 복사
              </strong>
              <button type="button" className="btn btn-sm" onClick={() => void onRefreshPrompt()} disabled={promptLoading}>
                <RefreshCw size={14} aria-hidden="true" /> 현재 프로필로 명령어 갱신
              </button>
            </div>

            <div className="field-row">
              <fieldset className="radio-fieldset" style={{ marginBlockEnd: '0.6rem' }}>
                <legend>실행할 CLI 선택</legend>
                <div className="radio-group">
                  <label className="radio-item">
                    <input
                      type="radio"
                      name="manual_cli"
                      value="gemini"
                      checked={cliChoice === 'gemini'}
                      onChange={() => setCliChoice('gemini')}
                    />
                    Gemini CLI
                  </label>
                  <label className="radio-item">
                    <input
                      type="radio"
                      name="manual_cli"
                      value="claude"
                      checked={cliChoice === 'claude'}
                      onChange={() => setCliChoice('claude')}
                    />
                    Claude CLI
                  </label>
                  <label className="radio-item">
                    <input
                      type="radio"
                      name="manual_cli"
                      value="prompt"
                      checked={cliChoice === 'prompt'}
                      onChange={() => setCliChoice('prompt')}
                    />
                    프롬프트 원문만
                  </label>
                </div>
              </fieldset>

              <fieldset className="radio-fieldset" style={{ marginBlockEnd: '0.6rem' }}>
                <legend>터미널 종류</legend>
                <div className="radio-group">
                  <label className="radio-item">
                    <input
                      type="radio"
                      name="manual_os"
                      value="unix"
                      checked={osChoice === 'unix'}
                      onChange={() => setOsChoice('unix')}
                      disabled={cliChoice === 'prompt'}
                    />
                    macOS / Linux
                  </label>
                  <label className="radio-item">
                    <input
                      type="radio"
                      name="manual_os"
                      value="win"
                      checked={osChoice === 'win'}
                      onChange={() => setOsChoice('win')}
                      disabled={cliChoice === 'prompt'}
                    />
                    Windows PowerShell
                  </label>
                </div>
              </fieldset>
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
              <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                복사 후 본인 PC 터미널에 붙여넣고 Enter를 누르면 JSON 포트폴리오 3안이 출력됩니다.
              </span>
              <CopyButton
                targetId={manualCmdId}
                label={cliChoice === 'prompt' ? '프롬프트 원문 복사' : '터미널 실행 명령어 복사'}
              />
            </div>
            <pre className="code-snippet-box">
              <code id={manualCmdId}>{promptLoading ? '명령어 생성 중...' : activeTerminalSnippet}</code>
            </pre>
          </div>

          <div className="card" style={{ padding: '0.95rem' }}>
            <h2 id={`${uid}-paste-heading`} style={{ margin: '0 0 0.45rem', fontSize: '0.92rem' }}>
              2단계. 내 PC 터미널에서 출력된 결과를 붙여넣고 백테스트 검증하기
            </h2>
            <form action="/api/ai/parse" method="POST" aria-labelledby={`${uid}-paste-heading`} onSubmit={handlePasteSubmit} noValidate>
              <div className="field">
                <label htmlFor={`${uid}-raw-json`}>
                  CLI 출력 JSON 응답 붙여넣기 <span aria-hidden="true">*</span>
                </label>
                <span id={`${uid}-paste-help`} style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                  앞뒤 안내 문구나 <code>```json</code> 코드블록이 섞여 있어도 서버가 JSON 객체만 자동 추출해 과거 시세 백테스트를 수행합니다.
                </span>
                <textarea
                  ref={rawJsonRef}
                  id={`${uid}-raw-json`}
                  name="raw_output"
                  rows={6}
                  required
                  placeholder='{"advisor_commentary": "...", "proposals": [...]}'
                  aria-invalid={pasteError ? 'true' : undefined}
                  aria-describedby={pasteError ? `${uid}-paste-err ${uid}-paste-help` : `${uid}-paste-help`}
                  value={rawJsonInput}
                  onChange={(e) => {
                    setRawJsonInput(e.target.value);
                    if (pasteError) setPasteError('');
                  }}
                />
                {pasteError && (
                  <span id={`${uid}-paste-err`} role="alert" style={{ fontSize: '0.81rem', color: 'var(--negative)', fontWeight: 600 }}>
                    {pasteError}
                  </span>
                )}
              </div>

              <button type="submit" className="btn btn-primary" style={{ inlineSize: '100%' }} disabled={pasteSubmitting}>
                {pasteSubmitting ? 'JSON 검증 및 과거 시세 백테스트 계산 중...' : '결과 적용 & 과거 시세 백테스트 검증'}
              </button>
            </form>
          </div>
        </div>
      )}
    </dialog>
  );
}
