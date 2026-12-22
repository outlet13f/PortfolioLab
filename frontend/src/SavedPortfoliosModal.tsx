import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Download, FileUp, FolderOpen, Trash2, TrendingUp } from 'lucide-react';
import { CopyButton, ensureCopyCommandListener, useDialogLightDismiss } from './ClientCliModal';
import type { PortfolioImportMode, PortfolioImportResponse, PortfolioRecord } from './types';

const SAMPLE_IMPORT_JSON = JSON.stringify(
  [
    {
      name: '내 연금저축 S&P·미국채 70/30',
      description: '연금저축 계좌 핵심 성장 + 국채 방어 포트폴리오',
      base_currency: 'KRW',
      benchmark: '360750',
      rebalance_freq: 'QUARTERLY',
      allocations: [
        { ticker: '360750', weight: 70, rationale: '미국 S&P500 장기 성장 코어' },
        { ticker: '305080', weight: 30, rationale: '달러 노출 미국채 10년 방어 자산' },
      ],
    },
  ],
  null,
  2,
);

function downloadJsonBlob(filename: string, data: unknown) {
  const text = JSON.stringify(data, null, 2);
  const blob = new Blob([text], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export interface SavedPortfoliosModalProps {
  dialogRef: React.RefObject<HTMLDialogElement>;
  savedPortfolios: PortfolioRecord[];
  /** Deployed site: the list lives only in this browser */
  storedInBrowser: boolean;
  onLoadPortfolio: (record: PortfolioRecord) => void;
  onSimulatePortfolio: (id: number) => void;
  onDeletePortfolio: (id: number) => Promise<void>;
  onImportPortfolios: (rawJson: string, mode: PortfolioImportMode) => Promise<PortfolioImportResponse>;
}

export function SavedPortfoliosModal({
  dialogRef,
  savedPortfolios,
  storedInBrowser,
  onLoadPortfolio,
  onSimulatePortfolio,
  onDeletePortfolio,
  onImportPortfolios,
}: SavedPortfoliosModalProps) {
  const uid = useId();
  const [showImport, setShowImport] = useState(false);
  const [importMode, setImportMode] = useState<PortfolioImportMode>('merge');
  const [rawJsonInput, setRawJsonInput] = useState('');
  const [fileHint, setFileHint] = useState('');
  const [importError, setImportError] = useState('');
  const [importSuccess, setImportSuccess] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const jsonTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  useDialogLightDismiss(dialogRef);

  useEffect(() => {
    ensureCopyCommandListener();
  }, []);

  const exportBundle = useMemo(
    () => ({
      format: 'portfoliolab-saved-portfolios',
      version: 1,
      exported_at: new Date().toISOString(),
      count: savedPortfolios.length,
      portfolios: savedPortfolios.map(({ id: _omitId, ...rest }) => rest),
    }),
    [savedPortfolios],
  );

  const exportBundleString = useMemo(() => JSON.stringify(exportBundle, null, 2), [exportBundle]);

  const handleDownloadAll = () => {
    const today = new Date().toISOString().slice(0, 10);
    downloadJsonBlob(`portfoliolab_saved_portfolios_${today}.json`, exportBundle);
  };

  const handleDownloadSingle = (sp: PortfolioRecord) => {
    const safeName = sp.name.trim().replace(/[\\/:*?"<>|\s]+/g, '_') || 'portfolio';
    const { id: _omitId, ...cleaned } = sp;
    downloadJsonBlob(`portfoliolab_${safeName}.json`, {
      format: 'portfoliolab-saved-portfolios',
      version: 1,
      exported_at: new Date().toISOString(),
      count: 1,
      portfolios: [cleaned],
    });
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setImportError('');
    setImportSuccess('');
    try {
      const text = await file.text();
      setRawJsonInput(text);
      setFileHint(`'${file.name}' 파일을 불러왔습니다. 아래 '저장 목록에 입력·반영하기' 버튼을 눌러 저장하세요.`);
    } catch {
      setImportError('선택한 파일을 읽지 못했습니다.');
    } finally {
      e.target.value = '';
    }
  };

  const handleImportSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = rawJsonInput.trim();
    if (!trimmed) {
      setImportError('백업 JSON 파일을 선택하거나 아래 입력창에 포트폴리오 JSON을 붙여넣어 주세요.');
      jsonTextareaRef.current?.focus();
      return;
    }
    setImportError('');
    setImportSuccess('');
    setSubmitting(true);
    try {
      const res = await onImportPortfolios(trimmed, importMode);
      setRawJsonInput('');
      setFileHint('');
      const parts: string[] = [];
      if (res.added_count > 0) parts.push(`${res.added_count}개 새로 추가`);
      if (res.updated_count > 0) parts.push(`${res.updated_count}개 덮어쓰기 업데이트`);
      setImportSuccess(
        `입력 완료: ${parts.join(', ') || '변경 없음'} (현재 저장 목록 총 ${res.total_count}개)`,
      );
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '포트폴리오 입력에 실패했습니다.');
      jsonTextareaRef.current?.focus();
    } finally {
      setSubmitting(false);
    }
  };

  const exportHiddenFieldId = `${uid}-export-json-source`;
  const importOpen = showImport || savedPortfolios.length === 0;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog"
      aria-labelledby={`${uid}-saved-title`}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="card-title" style={{ flexWrap: 'wrap' }}>
        <h1
          id={`${uid}-saved-title`}
          style={{ margin: 0, fontSize: '1.15rem', display: 'flex', alignItems: 'center', gap: '0.45rem' }}
        >
          <FolderOpen size={20} color="#1d4ed8" aria-hidden="true" />
          저장된 내 포트폴리오 ({savedPortfolios.length})
        </h1>

        <div className="btn-group">
          <button
            type="button"
            className="btn btn-sm"
            onClick={handleDownloadAll}
            disabled={savedPortfolios.length === 0}
          >
            <Download size={14} aria-hidden="true" /> 전체 내보내기 (.json)
          </button>

          {savedPortfolios.length > 0 && (
            <>
              <textarea
                id={exportHiddenFieldId}
                className="visually-hidden"
                readOnly
                tabIndex={-1}
                aria-hidden="true"
                value={exportBundleString}
              />
              <CopyButton targetId={exportHiddenFieldId} label="전체 JSON 복사" />
            </>
          )}

          {savedPortfolios.length > 0 && (
            <button
              type="button"
              className={`btn btn-sm ${showImport ? 'btn-primary' : ''}`}
              aria-expanded={showImport}
              onClick={() => {
                setShowImport((prev) => !prev);
                setImportError('');
                setImportSuccess('');
              }}
            >
              <FileUp size={14} aria-hidden="true" /> 입력하기 / 가져오기
            </button>
          )}

          <button type="button" className="btn btn-sm" onClick={() => dialogRef.current?.close()}>
            닫기
          </button>
        </div>
      </div>

      {importSuccess && (
        <div role="status" className="status-banner status-info" style={{ marginBlockEnd: '0.85rem' }}>
          <span>{importSuccess}</span>
          <button type="button" className="btn btn-sm" onClick={() => setImportSuccess('')}>
            확인
          </button>
        </div>
      )}

      {storedInBrowser && (
        <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem', margin: '0 0 0.85rem' }}>
          저장 목록과 보유 종목은 서버가 아니라 <strong>이 브라우저에만</strong> 저장됩니다. 사이트 데이터를 지우면 함께 사라지고 다른
          기기에서는 보이지 않으니, 필요하면 &lsquo;전체 내보내기&rsquo;로 백업하세요.
        </p>
      )}

      {/* Saved Portfolio List */}
      {savedPortfolios.length === 0 ? (
        <p style={{ color: 'var(--text-muted)', fontSize: '0.9rem', margin: '0 0 0.85rem' }}>
          현재 저장된 포트폴리오가 없습니다. 상단 &lsquo;현재 포트폴리오 저장&rsquo; 버튼을 누르거나, 아래{' '}
          <strong>포트폴리오 입력하기 / 파일 가져오기</strong>로 백업해 둔 목록을 복원할 수 있습니다.
        </p>
      ) : (
        <div className="alloc-list" style={{ marginBlockEnd: importOpen ? '1rem' : 0 }}>
          {savedPortfolios.map((sp) => (
            <div
              key={sp.id}
              className="alloc-row"
              style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}
            >
              <div>
                <strong>{sp.name}</strong> <span className="badge">{sp.base_currency}</span>
                <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>
                  {sp.allocations.map((a) => `${a.ticker} ${a.weight}%`).join(' · ')}
                </div>
              </div>
              <div className="btn-group">
                <button type="button" className="btn btn-sm btn-primary" onClick={() => onLoadPortfolio(sp)}>
                  불러오기
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    if (sp.id) onSimulatePortfolio(sp.id);
                  }}
                >
                  <TrendingUp size={14} aria-hidden="true" /> 시뮬레이션
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => handleDownloadSingle(sp)}
                >
                  <Download size={14} aria-hidden="true" /> JSON 내보내기
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  aria-label={`${sp.name} 삭제`}
                  onClick={() => {
                    if (sp.id) void onDeletePortfolio(sp.id);
                  }}
                >
                  <Trash2 size={14} aria-hidden="true" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Import / Direct Input Form (`modern-web-guidance: forms`) */}
      {importOpen && (
        <section
          className="card"
          aria-labelledby={`${uid}-import-heading`}
          style={{ background: 'var(--surface-muted)', padding: '1rem' }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap', marginBlockEnd: '0.55rem' }}>
            <h2 id={`${uid}-import-heading`} style={{ margin: 0, fontSize: '0.96rem', display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
              <FileUp size={16} color="#1d4ed8" aria-hidden="true" />
              포트폴리오 목록 입력하기 / 백업 파일 가져오기
            </h2>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setRawJsonInput(SAMPLE_IMPORT_JSON);
                setImportError('');
                setFileHint('예시 양식을 채웠습니다. 종목·비중·이름을 수정한 뒤 반영해 보세요.');
              }}
            >
              예시 양식 채우기
            </button>
          </div>

          <form
            action="/api/portfolios/import"
            method="POST"
            aria-labelledby={`${uid}-import-heading`}
            onSubmit={handleImportSubmit}
            noValidate
          >
            <div className="field">
              <label htmlFor={`${uid}-file-input`}>백업 JSON 파일에서 불러오기 (.json)</label>
              <input
                id={`${uid}-file-input`}
                name="backup_json_file"
                type="file"
                accept=".json,application/json"
                onChange={handleFileChange}
                style={{
                  font: 'inherit',
                  fontSize: '0.86rem',
                  padding: '0.45rem 0.6rem',
                  border: '1px solid var(--border-strong)',
                  borderRadius: '0.5rem',
                  background: 'var(--surface)',
                }}
              />
              {fileHint && (
                <span role="status" style={{ fontSize: '0.8rem', color: 'var(--accent-hover)', fontWeight: 600 }}>
                  {fileHint}
                </span>
              )}
            </div>

            <div className="field">
              <label htmlFor={`${uid}-json-input`}>
                포트폴리오 JSON 직접 입력 · 붙여넣기 <span aria-hidden="true">*</span>
              </label>
              <span id={`${uid}-json-help`} style={{ fontSize: '0.79rem', color: 'var(--text-muted)' }}>
                내보내기한 백업 파일 전체, 포트폴리오 배열(<code>[...]</code>), 또는 단일 포트폴리오 객체(<code>{'{...}'}</code>) 모두 입력할 수 있습니다.
              </span>
              <textarea
                ref={jsonTextareaRef}
                id={`${uid}-json-input`}
                name="raw_json"
                rows={6}
                required
                spellCheck={false}
                placeholder='[{"name": "내 포트폴리오", "base_currency": "KRW", "allocations": [{"ticker": "360750", "weight": 60}, {"ticker": "305080", "weight": 40}]}]'
                aria-invalid={importError ? 'true' : undefined}
                aria-describedby={importError ? `${uid}-import-err ${uid}-json-help` : `${uid}-json-help`}
                value={rawJsonInput}
                onChange={(e) => {
                  setRawJsonInput(e.target.value);
                  if (importError) setImportError('');
                }}
              />
              {importError && (
                <span id={`${uid}-import-err`} role="alert" style={{ fontSize: '0.81rem', color: 'var(--negative)', fontWeight: 600 }}>
                  {importError}
                </span>
              )}
            </div>

            <fieldset className="radio-fieldset" style={{ background: 'var(--surface)' }}>
              <legend>저장 목록 반영 방식</legend>
              <div className="radio-group" style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.35rem' }}>
                <label className="radio-item">
                  <input
                    type="radio"
                    name="import_mode"
                    value="merge"
                    checked={importMode === 'merge'}
                    onChange={() => setImportMode('merge')}
                  />
                  병합 — 같은 이름의 포트폴리오는 덮어쓰고 새 항목은 추가 (추천)
                </label>
                <label className="radio-item">
                  <input
                    type="radio"
                    name="import_mode"
                    value="append"
                    checked={importMode === 'append'}
                    onChange={() => setImportMode('append')}
                  />
                  모두 새로 추가 — 기존 항목을 유지하고 전부 별도 항목으로 추가
                </label>
                <label className="radio-item">
                  <input
                    type="radio"
                    name="import_mode"
                    value="replace"
                    checked={importMode === 'replace'}
                    onChange={() => setImportMode('replace')}
                  />
                  전체 교체 — 기존 저장 목록을 모두 지우고 입력한 목록으로 대체
                </label>
              </div>
            </fieldset>

            <button type="submit" className="btn btn-primary" style={{ inlineSize: '100%' }} disabled={submitting}>
              <FileUp size={16} aria-hidden="true" />
              {submitting ? '포트폴리오 검증 및 저장 중...' : '저장 목록에 입력 · 반영하기'}
            </button>
          </form>
        </section>
      )}
    </dialog>
  );
}
