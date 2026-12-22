import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Laptop,
  RefreshCw,
  ShieldCheck,
  Wallet,
  XCircle,
} from 'lucide-react';
import { api, type TossRouteOptions } from './api';
import { CopyButton, ensureCopyCommandListener, useDialogLightDismiss } from './ClientCliModal';
import type {
  PairedBridge,
  CurrencyCode,
  HoldingItem,
  LocalhostBridgeHealth,
  RebalanceAction,
  RebalanceResponse,
  TossAccountInfo,
  TossConfigStatus,
  TossExecuteOrdersResponse,
  TossOrderLineRequest,
  TossOrderRecord,
  TossSyncResponse,
} from './types';

const KR_ETF_BRAND_RE =
  /^(TIGER|KODEX|ACE|SOL|PLUS|KIWOOM|RISE|KBSTAR|HANARO|ARIRANG|TIMEFOLIO|WOORI|1Q|KOSEF|TREX|FOCUS|SMART|HK)\b|ETF|ETN/i;

export function inferIsKrEtf(ticker: string, name: string): boolean {
  if (!/^\d{6}$/.test(ticker.trim())) return true;
  if (KR_ETF_BRAND_RE.test(name.trim())) return true;
  return false;
}

export function roundKrxTickPreview(price: number, isEtf: boolean): number {
  const px = Math.max(1, Math.round(price));
  if (px < 2000) return px;
  if (isEtf) return Math.max(5, Math.floor(px / 5) * 5);
  let step = 1000;
  if (px < 5000) step = 5;
  else if (px < 20000) step = 10;
  else if (px < 50000) step = 50;
  else if (px < 200000) step = 100;
  else if (px < 500000) step = 500;
  return Math.max(step, Math.floor(px / step) * step);
}

interface StagedOrderRow extends TossOrderLineRequest {
  rowKey: string;
  enabled: boolean;
  /** Which of the order's three size fields this row edits */
  sizeField: 'quantity' | 'order_amount' | 'fractional_quantity';
}

function estimateNative(row: StagedOrderRow): number {
  if (row.sizeField === 'order_amount') return row.order_amount;
  return row[row.sizeField] * Math.max(0, row.price);
}

function buildStagedOrders(rebalanceRes: RebalanceResponse | null): StagedOrderRow[] {
  if (!rebalanceRes) return [];
  const allActions: RebalanceAction[] = [
    ...rebalanceRes.actions,
    ...rebalanceRes.unmapped_holdings,
  ];
  const actionable = allActions.filter(
    (a) => (a.action === 'BUY' || a.action === 'SELL') && a.delta_shares !== 0,
  );
  // SELL orders first so proceeds settle/free up buying power before BUY orders
  actionable.sort((a, b) => {
    const sa = a.action === 'SELL' ? 0 : 1;
    const sb = b.action === 'SELL' ? 0 : 1;
    if (sa !== sb) return sa - sb;
    return a.ticker.localeCompare(b.ticker);
  });

  return actionable.map((act, idx) => {
    const isKr = act.market === 'KR' || /^\d{6}$/.test(act.ticker);
    const isEtf = isKr ? inferIsKrEtf(act.ticker, act.name) : true;
    const rawPx = Math.max(0, act.price_native);
    const defaultPx = isKr
      ? roundKrxTickPreview(rawPx, isEtf)
      : Number(rawPx.toFixed(rawPx >= 1 ? 2 : 4));
    const shares = Math.abs(act.delta_shares);
    let sizeField: StagedOrderRow['sizeField'] = 'quantity';
    if (rebalanceRes.fractional_us && !isKr) {
      // Toss buys fractions by amount and sells them by quantity
      if (act.action === 'BUY') sizeField = 'order_amount';
      else if (!Number.isInteger(shares)) sizeField = 'fractional_quantity';
    }
    return {
      rowKey: `${act.ticker}-${act.action}-${idx}`,
      sizeField,
      enabled: true,
      symbol: act.ticker,
      name: act.name,
      market: isKr ? 'KR' : 'US',
      currency: isKr ? 'KRW' : 'USD',
      side: act.action === 'SELL' ? 'SELL' : 'BUY',
      order_type: sizeField === 'quantity' ? 'LIMIT' : 'MARKET',
      quantity: sizeField === 'quantity' ? shares : 0,
      order_amount: sizeField === 'order_amount' ? Math.abs(act.trade_amount_native) : 0,
      fractional_quantity: sizeField === 'fractional_quantity' ? shares : 0,
      price: defaultPx,
      is_etf: isEtf,
    };
  });
}

export interface TossBrokerModalProps {
  dialogRef: React.RefObject<HTMLDialogElement>;
  initialTab: 'execute' | 'sync' | 'orders';
  rebalanceRes: RebalanceResponse | null;
  baseCurrency: CurrencyCode;
  fxRate: number;
  serverTossStatus?: TossConfigStatus;
  localBridge: LocalhostBridgeHealth | null;
  pairedBridge: PairedBridge | null;
  onOpenCliBridgeModal: () => void;
  onProbeLocalhost: () => Promise<void>;
  onApplySyncedHoldings: (
    syncedHoldings: HoldingItem[],
    additionalCashInBase: number | null,
  ) => Promise<void>;
}

export function TossBrokerModal({
  dialogRef,
  initialTab,
  rebalanceRes,
  baseCurrency,
  fxRate,
  serverTossStatus,
  localBridge,
  pairedBridge,
  onOpenCliBridgeModal,
  onProbeLocalhost,
  onApplySyncedHoldings,
}: TossBrokerModalProps) {
  const uid = useId();
  const [tab, setTab] = useState<'execute' | 'sync' | 'orders'>(initialTab);
  const [osChoice, setOsChoice] = useState<'unix' | 'win'>('unix');

  const [liveTossStatus, setLiveTossStatus] = useState<TossConfigStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);

  // Account & Sync state
  const [accounts, setAccounts] = useState<TossAccountInfo[]>([]);
  const [selectedAccountSeq, setSelectedAccountSeq] = useState<number | null>(null);
  const [syncResult, setSyncResult] = useState<TossSyncResponse | null>(null);
  const [syncLoading, setSyncLoading] = useState(false);
  const [applyCashFromToss, setApplyCashFromToss] = useState(false);
  const [applyingSync, setApplyingSync] = useState(false);

  // Order Execution state
  const [stagedOrders, setStagedOrders] = useState<StagedOrderRow[]>([]);
  const [maxTotalKrw, setMaxTotalKrw] = useState<number>(200_000_000);
  const [haltBuyOnSellError, setHaltBuyOnSellError] = useState<boolean>(true);
  const [confirmLive, setConfirmLive] = useState<boolean>(false);
  const [execLoading, setExecLoading] = useState(false);
  const [execResult, setExecResult] = useState<TossExecuteOrdersResponse | null>(null);
  const [formError, setFormError] = useState('');

  // Open / Closed Orders query state
  const [orderStatusFilter, setOrderStatusFilter] = useState<'OPEN' | 'CLOSED'>('OPEN');
  const [brokerOrders, setBrokerOrders] = useState<TossOrderRecord[]>([]);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [cancelingId, setCancelingId] = useState<string>('');

  const confirmCheckboxRef = useRef<HTMLInputElement | null>(null);
  // Same orders after a failed or timed-out request → same ID, so the PC never sends them twice.
  const liveRequestRef = useRef<{ key: string; id: string } | null>(null);

  useDialogLightDismiss(dialogRef);

  useEffect(() => {
    ensureCopyCommandListener();
    if (typeof navigator !== 'undefined' && /Win/i.test(navigator.userAgent || '')) {
      setOsChoice('win');
    }
  }, []);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  // Rebuild staged orders whenever rebalance output changes
  useEffect(() => {
    setStagedOrders(buildStagedOrders(rebalanceRes));
    setConfirmLive(false);
    setExecResult(null);
    setFormError('');
  }, [rebalanceRes]);

  const isLocalServerOrigin = useMemo(() => {
    if (typeof window === 'undefined') return false;
    const h = window.location.hostname.toLowerCase();
    return h === '127.0.0.1' || h === 'localhost' || h === '::1';
  }, []);

  const routeOptions: TossRouteOptions = useMemo(() => {
    if (localBridge) {
      return { useLocalhostBridge: true };
    }
    if (pairedBridge?.online && pairedBridge.code) {
      return { bridgeCode: pairedBridge.code, bridgeToken: pairedBridge.token };
    }
    return {};
  }, [localBridge, pairedBridge]);

  const canReachLocalMachine = Boolean(localBridge || pairedBridge?.online || isLocalServerOrigin);

  const effectiveTossStatus: TossConfigStatus | null = useMemo(() => {
    if (liveTossStatus) return liveTossStatus;
    if (localBridge?.toss) return localBridge.toss;
    if (pairedBridge?.online && pairedBridge.toss) return pairedBridge.toss;
    if (isLocalServerOrigin && serverTossStatus) return serverTossStatus;
    return null;
  }, [liveTossStatus, localBridge, pairedBridge, isLocalServerOrigin, serverTossStatus]);

  const refreshTossStatus = async () => {
    setStatusLoading(true);
    setFormError('');
    try {
      await onProbeLocalhost();
      if (canReachLocalMachine) {
        const st = await api.getTossStatus(routeOptions);
        setLiveTossStatus(st);
        if (st.default_account_seq && selectedAccountSeq === null) {
          setSelectedAccountSeq(st.default_account_seq);
        }
      }
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '토스증권 상태 확인 실패');
    } finally {
      setStatusLoading(false);
    }
  };

  const effectiveFx = rebalanceRes?.fx_usdkrw || fxRate || 1380;

  const selectedOrders = useMemo(
    () => stagedOrders.filter((o) => o.enabled && o[o.sizeField] > 0),
    [stagedOrders],
  );

  const orderTotals = useMemo(() => {
    let sellKrw = 0;
    let buyKrw = 0;
    for (const o of selectedOrders) {
      const amtNative = estimateNative(o);
      const amtKrw = o.currency === 'KRW' ? amtNative : amtNative * effectiveFx;
      if (o.side === 'SELL') sellKrw += amtKrw;
      else buyKrw += amtKrw;
    }
    return {
      sellKrw: Math.round(sellKrw),
      buyKrw: Math.round(buyKrw),
      grossKrw: Math.round(sellKrw + buyKrw),
    };
  }, [selectedOrders, effectiveFx]);

  const updateOrderRow = (rowKey: string, patch: Partial<StagedOrderRow>) => {
    setStagedOrders((prev) =>
      prev.map((row) => (row.rowKey === rowKey ? { ...row, ...patch } : row)),
    );
    // Any edit invalidates prior live confirmation so modified orders require fresh confirmation
    setConfirmLive(false);
    if (formError) setFormError('');
  };

  const handleSyncAccount = async (overrideSeq?: number | null) => {
    setSyncLoading(true);
    setFormError('');
    try {
      const res = await api.syncTossAccount(
        overrideSeq !== undefined ? overrideSeq : selectedAccountSeq,
        routeOptions,
      );
      setSyncResult(res);
      setAccounts(res.accounts);
      setSelectedAccountSeq(res.selected_account_seq);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '토스증권 계좌 조회에 실패했습니다.');
    } finally {
      setSyncLoading(false);
    }
  };

  const handleApplySyncToWorkspace = async () => {
    if (!syncResult) return;
    setApplyingSync(true);
    setFormError('');
    try {
      let cashInBase: number | null = null;
      if (applyCashFromToss) {
        const totalKrw = syncResult.cash_krw + syncResult.cash_usd * effectiveFx;
        cashInBase =
          baseCurrency === 'KRW' ? Math.round(totalKrw) : Math.round((totalKrw / effectiveFx) * 100) / 100;
      }
      await onApplySyncedHoldings(syncResult.holdings, cashInBase);
      setTab('execute');
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '동기화된 잔고 반영에 실패했습니다.');
    } finally {
      setApplyingSync(false);
    }
  };

  const runOrderExecution = async (dryRun: boolean) => {
    if (selectedOrders.length === 0) {
      setFormError('전송할 주문을 1건 이상 선택해 주세요.');
      return;
    }
    for (const o of selectedOrders) {
      if (!Number.isFinite(o.price) || o.price <= 0) {
        setFormError(`${o.symbol} (${o.name}): 0보다 큰 주문 단가가 필요합니다. 시장가 주문은 지정가로 바꿔 참고 가격을 입력한 뒤 다시 선택하세요.`);
        return;
      }
    }
    if (!dryRun) {
      if (!canReachLocalMachine) {
        setFormError('원격 배포 서버에서는 먼저 내 PC 브리지를 연결해야 실전 주문을 전송할 수 있습니다.');
        return;
      }
      if (!confirmLive) {
        setFormError('실전 주문 전송 전 아래 2단계 최종 승인 체크박스를 선택해 주세요.');
        confirmCheckboxRef.current?.focus();
        return;
      }
    }

    setExecLoading(true);
    setFormError('');
    try {
      const payloadOrders: TossOrderLineRequest[] = selectedOrders.map((o) => ({
        symbol: o.symbol,
        name: o.name,
        market: o.market,
        currency: o.currency,
        side: o.side,
        order_type: o.order_type,
        quantity: o.quantity,
        order_amount: o.order_amount,
        fractional_quantity: o.fractional_quantity,
        price: o.price, // MARKET: only used to check the order limit
        is_etf: o.is_etf,
      }));
      const key = JSON.stringify([selectedAccountSeq, haltBuyOnSellError, payloadOrders]);
      if (!dryRun && liveRequestRef.current?.key !== key) {
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        liveRequestRef.current = { key, id: Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('') };
      }
      const res = await api.executeTossOrders(
        {
          request_id: dryRun ? '' : liveRequestRef.current?.id,
          account_seq: selectedAccountSeq,
          dry_run: dryRun,
          confirm_live: dryRun ? false : confirmLive,
          halt_buy_on_sell_error: haltBuyOnSellError,
          max_total_krw: maxTotalKrw,
          fx_usdkrw: effectiveFx,
          orders: payloadOrders,
        },
        routeOptions,
      );
      setExecResult(res);
      if (!dryRun) {
        liveRequestRef.current = null;
        setConfirmLive(false);
      }
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '토스증권 주문 요청에 실패했습니다.');
    } finally {
      setExecLoading(false);
    }
  };

  const handleLoadBrokerOrders = async (filterOverride?: 'OPEN' | 'CLOSED') => {
    const targetFilter = filterOverride ?? orderStatusFilter;
    setOrdersLoading(true);
    setFormError('');
    try {
      const res = await api.listTossOrders(
        { account_seq: selectedAccountSeq, status_filter: targetFilter },
        routeOptions,
      );
      setBrokerOrders(res.orders);
      if (res.accounts.length > 0) setAccounts(res.accounts);
      setSelectedAccountSeq(res.selected_account_seq);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '주문 내역 조회에 실패했습니다.');
    } finally {
      setOrdersLoading(false);
    }
  };

  const handleCancelBrokerOrder = async (orderId: string) => {
    if (!orderId) return;
    setCancelingId(orderId);
    setFormError('');
    try {
      await api.cancelTossOrder({ order_id: orderId, account_seq: selectedAccountSeq }, routeOptions);
      await handleLoadBrokerOrders('OPEN');
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '주문 취소에 실패했습니다.');
    } finally {
      setCancelingId('');
    }
  };

  const serverOrigin = typeof window !== 'undefined' ? window.location.origin : '';
  const initCmd =
    osChoice === 'unix'
      ? isLocalServerOrigin
        ? 'uv run portfoliolab --init-toss'
        : `curl -fsSL ${serverOrigin}/bridge.py | python3 - --init-toss`
      : `irm ${serverOrigin}/bridge.py -OutFile portfoliolab_bridge.py; python portfoliolab_bridge.py --init-toss`;
  const runCmd =
    osChoice === 'unix'
      ? `curl -fsSL ${serverOrigin}/bridge.py | python3`
      : `python portfoliolab_bridge.py`;

  const initCmdId = `${uid}-toss-init-cmd`;
  const runCmdId = `${uid}-toss-run-cmd`;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog"
      style={{ maxInlineSize: 'min(980px, 95vw)' }}
      aria-labelledby={`${uid}-toss-title`}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="card-title" style={{ flexWrap: 'wrap' }}>
        <h1
          id={`${uid}-toss-title`}
          style={{ margin: 0, fontSize: '1.15rem', display: 'flex', alignItems: 'center', gap: '0.45rem' }}
        >
          <ShieldCheck size={21} color="#1d4ed8" aria-hidden="true" />
          토스증권 Open API 실전 잔고 · 리밸런싱 주문 연동
        </h1>
        <div className="btn-group">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void refreshTossStatus()}
            disabled={statusLoading}
          >
            <RefreshCw size={14} aria-hidden="true" /> 상태 새로고침
          </button>
          <button type="button" className="btn btn-sm" onClick={() => dialogRef.current?.close()}>
            닫기
          </button>
        </div>
      </div>

      {/* Security & Local Bridge Status Banner */}
      <div
        className={`cli-connect-box ${
          canReachLocalMachine && effectiveTossStatus?.configured ? 'is-connected' : ''
        }`}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
          <div>
            <strong style={{ fontSize: '0.88rem', display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
              <Laptop size={16} color="#1d4ed8" aria-hidden="true" />
              {localBridge
                ? `내 PC 로컬 브리지 직접 연결됨 (${localBridge.platform} · 127.0.0.1)`
                : pairedBridge?.online
                  ? `내 PC 페어링 브리지 연결됨 (${pairedBridge.platform} · 코드 ${pairedBridge.code})`
                  : isLocalServerOrigin
                    ? '내 PC 로컬 대시보드 직접 실행 중'
                    : '내 PC 브리지 미연결 (원격 서버 접속 중)'}
            </strong>
            <div style={{ fontSize: '0.81rem', color: 'var(--text-muted)', marginBlockStart: '0.2rem' }}>
              {effectiveTossStatus?.configured ? (
                <>
                  토스 Open API 키: <strong className="text-pos">설정됨 ({effectiveTossStatus.client_id_hint})</strong> · 위치:{' '}
                  <code>{effectiveTossStatus.source}</code>
                </>
              ) : canReachLocalMachine ? (
                <>
                  토스 Open API 키: <strong>미설정</strong> — 내 PC 전용 파일(
                  <code>{effectiveTossStatus?.config_path || '~/.portfoliolab/toss.json'}</code>)에 Client ID/Secret을 등록해 주세요.
                </>
              ) : (
                <>
                  보안을 위해 토스증권 API 키는 배포 서버에 저장하지 않고 <strong>접속자 본인 PC 브리지</strong>에서만 실행됩니다.
                </>
              )}
            </div>
          </div>

          {!isLocalServerOrigin && (
            <button type="button" className="btn btn-sm" onClick={onOpenCliBridgeModal}>
              <Laptop size={14} aria-hidden="true" />
              {localBridge || pairedBridge?.online ? 'PC 브리지 설정' : '내 PC 브리지 연결하기'}
            </button>
          )}
        </div>

        <details style={{ marginBlockStart: '0.55rem', fontSize: '0.82rem' }}>
          <summary style={{ cursor: 'pointer', fontWeight: 600, color: 'var(--accent)' }}>
            처음 연동하시나요? 내 PC 토스증권 Open API 1분 설정 안내 열기
          </summary>
          <div style={{ marginBlockStart: '0.6rem', paddingBlockStart: '0.55rem', borderBlockStart: '1px solid var(--border)' }}>
            <ol style={{ margin: '0 0 0.65rem', paddingInlineStart: '1.25rem', lineHeight: 1.6 }}>
              <li>
                토스증권 Open API 센터(<code>https://openapi.tossinvest.com</code>)에서 개인용 API 키(
                <strong>Client ID</strong> · <strong>Client Secret</strong>)를 발급받고 <strong>현재 내 PC의 공인 IP를 허용 IP로 등록</strong>합니다.
              </li>
              <li>아래 명령어로 내 PC 전용 설정 파일(<code>~/.portfoliolab/toss.json</code>, 소유자 0600 권한)을 생성한 뒤 키를 입력합니다.</li>
              {!isLocalServerOrigin && (
                <li>내 PC에서 브리지 스크립트를 실행한 뒤 위 <strong>상태 새로고침</strong>을 누르면 즉시 연동됩니다.</li>
              )}
            </ol>

            <fieldset className="radio-fieldset" style={{ marginBlockEnd: '0.55rem', background: 'var(--surface)' }}>
              <legend>내 PC 운영체제</legend>
              <div className="radio-group">
                <label className="radio-item">
                  <input
                    type="radio"
                    name="toss_guide_os"
                    value="unix"
                    checked={osChoice === 'unix'}
                    onChange={() => setOsChoice('unix')}
                  />
                  macOS / Linux
                </label>
                <label className="radio-item">
                  <input
                    type="radio"
                    name="toss_guide_os"
                    value="win"
                    checked={osChoice === 'win'}
                    onChange={() => setOsChoice('win')}
                  />
                  Windows PowerShell
                </label>
              </div>
            </fieldset>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
              <span>① 키 템플릿 파일 생성 명령어</span>
              <CopyButton targetId={initCmdId} label="템플릿 생성 명령어 복사" />
            </div>
            <pre className="code-snippet-box" style={{ marginBlockEnd: '0.55rem' }}>
              <code id={initCmdId}>{initCmd}</code>
            </pre>

            {!isLocalServerOrigin && (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
                  <span>② 내 PC 브리지 실행 명령어</span>
                  <CopyButton targetId={runCmdId} label="브리지 실행 명령어 복사" />
                </div>
                <pre className="code-snippet-box">
                  <code id={runCmdId}>{runCmd}</code>
                </pre>
              </>
            )}
          </div>
        </details>
      </div>

      {/* Account Selector Bar */}
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'end',
          justifyContent: 'space-between',
          gap: '0.75rem',
          marginBlockEnd: '0.85rem',
          padding: '0.7rem 0.85rem',
          background: 'var(--surface-muted)',
          border: '1px solid var(--border)',
          borderRadius: '0.55rem',
        }}
      >
        <div style={{ flex: '1 1 260px' }}>
          <label
            htmlFor={`${uid}-account-select`}
            style={{ display: 'block', fontSize: '0.8rem', fontWeight: 700, marginBlockEnd: '0.25rem' }}
          >
            대상 토스증권 계좌 선택
          </label>
          {accounts.length > 0 ? (
            <select
              id={`${uid}-account-select`}
              name="account_seq"
              value={selectedAccountSeq ?? ''}
              onChange={(e) => {
                const nextSeq = e.target.value ? Number(e.target.value) : null;
                setSelectedAccountSeq(nextSeq);
                setConfirmLive(false);
              }}
            >
              {accounts.map((acc) => (
                <option key={acc.account_seq} value={acc.account_seq}>
                  {acc.label} [{acc.mapped_account_type}]
                </option>
              ))}
            </select>
          ) : (
            <div style={{ fontSize: '0.83rem', color: 'var(--text-muted)' }}>
              우측 <strong>&lsquo;계좌 · 예수금 조회&rsquo;</strong> 버튼을 누르면 내 토스증권 계좌 목록과 원화·달러 매수가능금액을 불러옵니다.
            </div>
          )}
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.45rem' }}>
          {syncResult && (
            <>
              <span className="badge badge-ok">
                원화 매수가능 ₩{syncResult.cash_krw.toLocaleString('ko-KR')}
              </span>
              <span className="badge badge-ok">
                달러 매수가능 ${syncResult.cash_usd.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
              </span>
            </>
          )}
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void handleSyncAccount()}
            disabled={syncLoading}
          >
            <Wallet size={14} aria-hidden="true" />
            {syncLoading ? '토스 계좌 조회 중...' : '계좌 · 예수금 조회'}
          </button>
        </div>
      </div>

      {/* Mode Selector (`forms` Selection Control Matrix: 3 options -> radio buttons) */}
      <fieldset className="radio-fieldset">
        <legend>토스증권 작업 선택</legend>
        <div className="radio-group">
          <label className="radio-item">
            <input
              type="radio"
              name="toss_modal_mode"
              value="execute"
              checked={tab === 'execute'}
              onChange={() => setTab('execute')}
            />
            1. 리밸런싱 주문 검증 & 전송 ({stagedOrders.length}건)
          </label>
          <label className="radio-item">
            <input
              type="radio"
              name="toss_modal_mode"
              value="sync"
              checked={tab === 'sync'}
              onChange={() => setTab('sync')}
            />
            2. 계좌 보유잔고 동기화
          </label>
          <label className="radio-item">
            <input
              type="radio"
              name="toss_modal_mode"
              value="orders"
              checked={tab === 'orders'}
              onChange={() => {
                setTab('orders');
                if (brokerOrders.length === 0 && !ordersLoading && effectiveTossStatus?.configured) {
                  void handleLoadBrokerOrders('OPEN');
                }
              }}
            />
            3. 미체결 · 체결 조회 및 주문 취소
          </label>
        </div>
      </fieldset>

      {formError && (
        <div role="alert" className="status-banner status-error" style={{ marginBlockEnd: '0.85rem' }}>
          <span>{formError}</span>
          <button type="button" className="btn btn-sm" onClick={() => setFormError('')}>
            닫기
          </button>
        </div>
      )}

      {/* ==================== TAB 1: ORDER STAGING, DRY-RUN & LIVE EXECUTION ==================== */}
      {tab === 'execute' && (
        <form
          action="/api/toss/orders/execute"
          method="POST"
          aria-labelledby={`${uid}-toss-title`}
          onSubmit={(e) => {
            e.preventDefault();
            void runOrderExecution(false);
          }}
          noValidate
        >
          {stagedOrders.length === 0 ? (
            <div className="card" style={{ background: 'var(--surface-muted)', textAlign: 'center', padding: '1.4rem' }}>
              <p style={{ margin: '0 0 0.7rem', fontSize: '0.9rem', color: 'var(--text-muted)' }}>
                현재 전송할 매수·매도 리밸런싱 주문이 없습니다. 먼저 보유 자산을 입력하거나 토스 계좌 잔고를 불러온 뒤 리밸런싱 주문표를 계산해 주세요.
              </p>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => setTab('sync')}>
                <Wallet size={14} aria-hidden="true" /> 토스증권 보유잔고 먼저 동기화하기
              </button>
            </div>
          ) : (
            <>
              <div
                tabIndex={0}
                role="region"
                aria-labelledby={`${uid}-order-stage-cap`}
                className="table-wrapper"
                style={{ marginBlockEnd: '0.9rem' }}
              >
                <table
                  className="data-table"
                  style={
                    {
                      '--label-2': '"구분"',
                      '--label-3': '"주문유형"',
                      '--label-4': '"주문 수량·금액"',
                      '--label-5': '"주문단가"',
                      '--label-6': '"예상 주문금액"',
                    } as React.CSSProperties
                  }
                >
                  <caption id={`${uid}-order-stage-cap`}>
                    전송 대기 주문표 — 매도(SELL) 우선 실행 후 매수(BUY) 순차 전송 (환율 {effectiveFx.toLocaleString()}원/USD)
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">선택 · 종목</th>
                      <th scope="col">구분</th>
                      <th scope="col">주문유형</th>
                      <th scope="col" className="num">주문 수량·금액</th>
                      <th scope="col" className="num">주문단가</th>
                      <th scope="col" className="num">예상 주문금액</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stagedOrders.map((row) => {
                      const estNative = estimateNative(row);
                      return (
                        <tr key={row.rowKey} style={{ opacity: row.enabled ? 1 : 0.55 }}>
                          <th scope="row">
                            <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                              <input
                                id={`${uid}-chk-${row.rowKey}`}
                                name={`enable_${row.rowKey}`}
                                type="checkbox"
                                checked={row.enabled}
                                aria-label={`${row.symbol} ${row.name} 주문 포함`}
                                onChange={(e) => updateOrderRow(row.rowKey, { enabled: e.target.checked })}
                              />
                              <div>
                                <div>
                                  <strong>{row.symbol}</strong> · {row.name}
                                </div>
                                {row.market === 'KR' && (
                                  <label
                                    style={{
                                      display: 'inline-flex',
                                      alignItems: 'center',
                                      gap: '0.25rem',
                                      fontSize: '0.73rem',
                                      fontWeight: 500,
                                      color: 'var(--text-muted)',
                                    }}
                                  >
                                    <input
                                      type="checkbox"
                                      name={`etf_${row.rowKey}`}
                                      checked={row.is_etf}
                                      style={{ inlineSize: '0.85rem', blockSize: '0.85rem' }}
                                      onChange={(e) => {
                                        const nextEtf = e.target.checked;
                                        updateOrderRow(row.rowKey, {
                                          is_etf: nextEtf,
                                          price: roundKrxTickPreview(row.price, nextEtf),
                                        });
                                      }}
                                    />
                                    국내 ETF 호가단위(5원)
                                  </label>
                                )}
                              </div>
                            </div>
                          </th>
                          <td>
                            <span
                              className={`badge ${row.side === 'BUY' ? 'badge-ok' : ''}`}
                              style={
                                row.side === 'SELL'
                                  ? { background: 'var(--negative-bg)', color: 'var(--negative)', borderColor: '#fca5a5' }
                                  : undefined
                              }
                            >
                              {row.side === 'SELL' ? '1순위 매도 SELL' : '2순위 매수 BUY'}
                            </span>
                          </td>
                          <td>
                            {row.sizeField !== 'quantity' ? (
                              <span className="badge">시장가 · 소수점</span>
                            ) : (
                              <select
                                name={`type_${row.rowKey}`}
                                aria-label={`${row.symbol} 주문 유형`}
                                value={row.order_type}
                                style={{ minBlockSize: '36px', padding: '0.25rem 0.5rem', fontSize: '0.84rem', inlineSize: 'auto' }}
                                onChange={(e) =>
                                  updateOrderRow(row.rowKey, {
                                    order_type: e.target.value as 'LIMIT' | 'MARKET',
                                  })
                                }
                              >
                                <option value="LIMIT">지정가 (LIMIT)</option>
                                <option value="MARKET">시장가 (MARKET)</option>
                              </select>
                            )}
                          </td>
                          <td className="num">
                            {row.sizeField === 'order_amount' && '$ '}
                            <input
                              name={`qty_${row.rowKey}`}
                              type="number"
                              min={row.sizeField === 'quantity' ? 1 : 0}
                              step={row.sizeField === 'quantity' ? 1 : row.sizeField === 'order_amount' ? 0.01 : 0.000001}
                              aria-label={`${row.symbol} ${row.sizeField === 'order_amount' ? '주문 금액 (USD)' : '주문 수량'}`}
                              value={row[row.sizeField]}
                              style={{
                                inlineSize: row.sizeField === 'quantity' ? '86px' : '110px',
                                minBlockSize: '36px',
                                padding: '0.25rem 0.45rem',
                                fontSize: '0.86rem',
                                textAlign: 'end',
                              }}
                              onChange={(e) => {
                                const value = Number(e.target.value) || 0;
                                updateOrderRow(row.rowKey, {
                                  [row.sizeField]:
                                    row.sizeField === 'quantity' ? Math.max(1, Math.round(value)) : Math.max(0, value),
                                });
                              }}
                            />
                            {row.sizeField === 'order_amount' && row.price > 0 && (
                              <div style={{ fontSize: '0.74rem', color: 'var(--text-muted)' }}>
                                약 {(row.order_amount / row.price).toFixed(4)}주
                              </div>
                            )}
                          </td>
                          <td className="num">
                            {row.order_type === 'MARKET' ? (
                              <span className="badge">시장가 체결</span>
                            ) : (
                              <input
                                name={`px_${row.rowKey}`}
                                type="number"
                                min={0}
                                step={row.currency === 'KRW' ? (row.is_etf ? 5 : 1) : 0.01}
                                aria-label={`${row.symbol} 지정가 단가 (${row.currency})`}
                                value={row.price}
                                style={{
                                  inlineSize: '116px',
                                  minBlockSize: '36px',
                                  padding: '0.25rem 0.45rem',
                                  fontSize: '0.86rem',
                                  textAlign: 'end',
                                }}
                                onChange={(e) =>
                                  updateOrderRow(row.rowKey, {
                                    price: Math.max(0, Number(e.target.value) || 0),
                                  })
                                }
                              />
                            )}
                          </td>
                          <td className="num">
                            <strong>
                              {row.currency === 'KRW'
                                ? `₩${Math.round(estNative).toLocaleString('ko-KR')}`
                                : `$${estNative.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
                            </strong>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {stagedOrders.some((o) => o.sizeField !== 'quantity') && (
                <p className="cli-connect-box" style={{ fontSize: '0.83rem' }}>
                  소수점 주문은 <strong>시장가</strong>라 실제 체결 가격이 달라질 수 있고, <strong>미국 정규장 시작부터 종료 1시간 전까지만</strong>{' '}
                  접수됩니다. 가상 검증을 하면 지금 접수되는지 알려 드립니다.
                </p>
              )}

              {/* Safety Guard Settings */}
              <fieldset className="radio-fieldset" style={{ background: 'var(--surface-muted)' }}>
                <legend>주문 안전장치 설정</legend>
                <div className="field-row" style={{ alignItems: 'center', marginBlockStart: '0.25rem' }}>
                  <div className="field" style={{ marginBlockEnd: 0 }}>
                    <label htmlFor={`${uid}-max-krw`}>1회 총 주문 안전 상한액 (원화 환산)</label>
                    <input
                      id={`${uid}-max-krw`}
                      name="max_total_krw"
                      type="number"
                      min={100000}
                      step={1000000}
                      value={maxTotalKrw}
                      onChange={(e) => setMaxTotalKrw(Math.max(100_000, Number(e.target.value) || 10_000_000))}
                    />
                    <span style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>내 PC toss.json의 max_order_krw(기본 2억 원)보다 높일 수는 없습니다.</span>
                  </div>
                  <div style={{ fontSize: '0.82rem' }}>
                    <div>
                      예상 매도 합계: <strong>₩{orderTotals.sellKrw.toLocaleString('ko-KR')}</strong>
                    </div>
                    <div>
                      예상 매수 합계: <strong>₩{orderTotals.buyKrw.toLocaleString('ko-KR')}</strong>
                    </div>
                    <div>
                      선택 총 주문액 ({selectedOrders.length}건):{' '}
                      <strong className={orderTotals.grossKrw > maxTotalKrw ? 'text-neg' : 'text-pos'}>
                        ₩{orderTotals.grossKrw.toLocaleString('ko-KR')}
                      </strong>
                    </div>
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBlockStart: '0.65rem' }}>
                  <input
                    id={`${uid}-halt-sell-err`}
                    name="halt_buy_on_sell_error"
                    type="checkbox"
                    checked={haltBuyOnSellError}
                    onChange={(e) => setHaltBuyOnSellError(e.target.checked)}
                  />
                  <label htmlFor={`${uid}-halt-sell-err`} style={{ fontSize: '0.84rem' }}>
                    선행 매도(SELL) 주문 중 1건이라도 실패하면 예수금 부족 방지를 위해 후속 매수(BUY) 주문 자동 중단
                  </label>
                </div>
              </fieldset>

              {/* Step 1: Safe Dry-Run Button */}
              <div style={{ marginBlockEnd: '0.9rem' }}>
                <button
                  type="button"
                  className="btn"
                  style={{ inlineSize: '100%', borderColor: 'var(--accent)', color: 'var(--accent)' }}
                  disabled={execLoading || selectedOrders.length === 0}
                  onClick={() => void runOrderExecution(true)}
                >
                  <ShieldCheck size={17} aria-hidden="true" />
                  {execLoading
                    ? '토스증권 주문 규격 및 예수금 확인 중...'
                    : `1단계: 가상 주문 사전 검증 (Dry-Run · 실제 주문 미전송 · ${selectedOrders.length}건)`}
                </button>
              </div>

              {/* Execution / Dry-Run Result Feedback */}
              {execResult && (
                <div
                  role="status"
                  className="card"
                  style={{
                    marginBlockEnd: '0.9rem',
                    padding: '0.9rem',
                    borderColor: execResult.ok ? '#6ee7b7' : '#fca5a5',
                    background: execResult.dry_run ? 'var(--surface-muted)' : execResult.ok ? '#ecfdf5' : '#fff5f5',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap', marginBlockEnd: '0.45rem' }}>
                    <strong style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', fontSize: '0.9rem' }}>
                      {execResult.ok ? (
                        <CheckCircle2 size={17} color="#047857" aria-hidden="true" />
                      ) : (
                        <AlertTriangle size={17} color="#b91c1c" aria-hidden="true" />
                      )}
                      {execResult.dry_run ? '[가상 검증 결과 — 실제 주문 미전송]' : '[토스증권 실계좌 주문 전송 결과]'}
                    </strong>
                    <span className="badge">
                      원화 환산 총액 ₩{execResult.gross_order_krw.toLocaleString('ko-KR')}
                    </span>
                  </div>
                  <p style={{ margin: '0 0 0.6rem', fontSize: '0.83rem' }}>{execResult.cash_check_note}</p>

                  <ul style={{ listStyle: 'none', padding: 0, margin: 0, fontSize: '0.82rem', display: 'grid', gap: '0.3rem' }}>
                    {execResult.results.map((r) => (
                      <li
                        key={r.client_order_id}
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          gap: '0.5rem',
                          flexWrap: 'wrap',
                          padding: '0.35rem 0.55rem',
                          background: 'var(--surface)',
                          borderRadius: '0.4rem',
                          border: '1px solid var(--border)',
                        }}
                      >
                        <span>
                          <strong>{r.side}</strong> {r.symbol} ({r.name}) · <strong>{r.size_label ?? `${r.quantity}주`}</strong> @{' '}
                          {r.currency === 'KRW' && r.price !== '시장가'
                            ? `₩${Number(r.price).toLocaleString('ko-KR')}`
                            : r.currency === 'USD' && r.price !== '시장가'
                              ? `$${r.price}`
                              : r.price}
                        </span>
                        <span
                          className={
                            r.status === 'FAILED' ? 'text-neg' : r.status === 'SUBMITTED' || r.status === 'DRY_RUN_OK' ? 'text-pos' : ''
                          }
                          style={{ fontWeight: 600 }}
                        >
                          {r.message}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Step 2: Explicit Live Order Approval & Submit */}
              <div
                style={{
                  border: '1px solid #f59e0b',
                  background: 'var(--warn-bg)',
                  borderRadius: '0.55rem',
                  padding: '0.85rem 0.95rem',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: '0.5rem', marginBlockEnd: '0.65rem' }}>
                  <input
                    ref={confirmCheckboxRef}
                    id={`${uid}-confirm-live`}
                    name="confirm_live"
                    type="checkbox"
                    checked={confirmLive}
                    onChange={(e) => {
                      setConfirmLive(e.target.checked);
                      if (e.target.checked && formError) setFormError('');
                    }}
                    style={{ marginBlockStart: '0.2rem' }}
                  />
                  <label htmlFor={`${uid}-confirm-live`} style={{ fontSize: '0.84rem', fontWeight: 700, color: 'var(--warn-text)' }}>
                    [2단계 실전 주문 최종 승인] 위 종목·수량·지정가 및 대상 계좌를 직접 확인했으며, 내 토스증권 실계좌로 실제 매도·매수 주문을 전송하는 것에 동의합니다. 전송하면 내 PC 터미널에서 한 번 더 승인을 요청합니다.
                  </label>
                </div>

                <button
                  type="submit"
                  className="btn btn-primary"
                  style={{ inlineSize: '100%' }}
                  disabled={execLoading || selectedOrders.length === 0}
                >
                  {execLoading
                    ? '내 PC 터미널에서 yes 를 입력해 승인하세요 (90초)...'
                    : `2단계: 토스증권 실계좌 주문 전송 (${selectedOrders.length}건)`}
                </button>
              </div>
            </>
          )}
        </form>
      )}

      {/* ==================== TAB 2: ACCOUNT HOLDINGS & BUYING POWER SYNC ==================== */}
      {tab === 'sync' && (
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap', marginBlockEnd: '0.85rem' }}>
            <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-muted)' }}>
              토스증권 계좌에 보유 중인 국내·미국 주식/ETF 수량과 평균매입단가, 매수가능 예수금을 한 번에 불러와 리밸런싱 주문표를 계산합니다.
            </p>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => void handleSyncAccount()}
              disabled={syncLoading}
            >
              <RefreshCw size={14} aria-hidden="true" />
              {syncLoading ? '토스 잔고 불러오는 중...' : '토스증권 보유잔고 불러오기'}
            </button>
          </div>

          {syncResult && (
            <div className="card" style={{ background: 'var(--surface-muted)' }}>
              <div className="kpi-grid">
                <div className="kpi-card">
                  <div className="kpi-label">보유 종목 수</div>
                  <div className="kpi-val">{syncResult.holdings.length}종목</div>
                  <div className="kpi-sub">계좌 #{syncResult.selected_account_seq}</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">원화 매수가능 예수금</div>
                  <div className="kpi-val">₩{syncResult.cash_krw.toLocaleString('ko-KR')}</div>
                  <div className="kpi-sub">KRW 주문가능금액</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">달러 매수가능 예수금</div>
                  <div className="kpi-val">
                    ${syncResult.cash_usd.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                  <div className="kpi-sub">USD 주문가능금액</div>
                </div>
              </div>

              {syncResult.holdings.length > 0 && (
                <div
                  tabIndex={0}
                  role="region"
                  aria-labelledby={`${uid}-sync-hold-cap`}
                  className="table-wrapper"
                  style={{ marginBlockEnd: '0.85rem', background: 'var(--surface)' }}
                >
                  <table
                    className="data-table"
                    style={
                      {
                        '--label-2': '"종목명"',
                        '--label-3': '"보유수량"',
                        '--label-4': '"평균단가"',
                        '--label-5': '"현재가"',
                      } as React.CSSProperties
                    }
                  >
                    <caption id={`${uid}-sync-hold-cap`}>조회된 토스증권 보유 종목 목록</caption>
                    <thead>
                      <tr>
                        <th scope="col">티커</th>
                        <th scope="col">종목명</th>
                        <th scope="col" className="num">보유수량</th>
                        <th scope="col" className="num">평균단가</th>
                        <th scope="col" className="num">현재가</th>
                      </tr>
                    </thead>
                    <tbody>
                      {syncResult.holdings.map((h) => (
                        <tr key={h.ticker}>
                          <th scope="row">{h.ticker}</th>
                          <td>{h.name}</td>
                          <td className="num">{h.quantity.toLocaleString('ko-KR')}주</td>
                          <td className="num">
                            {h.currency === 'KRW' ? `₩${h.avg_cost.toLocaleString('ko-KR')}` : `$${h.avg_cost}`}
                          </td>
                          <td className="num">
                            {h.current_price != null
                              ? h.currency === 'KRW'
                                ? `₩${h.current_price.toLocaleString('ko-KR')}`
                                : `$${h.current_price}`
                              : '-'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBlockEnd: '0.8rem' }}>
                <input
                  id={`${uid}-apply-cash`}
                  name="apply_toss_cash"
                  type="checkbox"
                  checked={applyCashFromToss}
                  onChange={(e) => setApplyCashFromToss(e.target.checked)}
                />
                <label htmlFor={`${uid}-apply-cash`} style={{ fontSize: '0.85rem', fontWeight: 600 }}>
                  계좌 내 매수가능 예수금(원화+달러 환산)도 리밸런싱 &lsquo;추가 납입 현금&rsquo;으로 함께 반영하기
                </label>
              </div>

              <button
                type="button"
                className="btn btn-primary"
                style={{ inlineSize: '100%' }}
                disabled={applyingSync}
                onClick={() => void handleApplySyncToWorkspace()}
              >
                {applyingSync
                  ? '보유 자산 저장 및 리밸런싱 주문표 재계산 중...'
                  : `이 잔고(${syncResult.holdings.length}종목)를 보유 자산에 반영 & 리밸런싱 주문표 계산`}
              </button>
            </div>
          )}
        </div>
      )}

      {/* ==================== TAB 3: OPEN / CLOSED ORDERS & CANCEL ==================== */}
      {tab === 'orders' && (
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap', marginBlockEnd: '0.8rem' }}>
            <fieldset className="radio-fieldset" style={{ marginBlockEnd: 0 }}>
              <legend>주문 상태 필터</legend>
              <div className="radio-group">
                <label className="radio-item">
                  <input
                    type="radio"
                    name="toss_order_filter"
                    value="OPEN"
                    checked={orderStatusFilter === 'OPEN'}
                    onChange={() => {
                      setOrderStatusFilter('OPEN');
                      void handleLoadBrokerOrders('OPEN');
                    }}
                  />
                  미체결 주문 (OPEN)
                </label>
                <label className="radio-item">
                  <input
                    type="radio"
                    name="toss_order_filter"
                    value="CLOSED"
                    checked={orderStatusFilter === 'CLOSED'}
                    onChange={() => {
                      setOrderStatusFilter('CLOSED');
                      void handleLoadBrokerOrders('CLOSED');
                    }}
                  />
                  체결 · 취소 완료 (CLOSED)
                </label>
              </div>
            </fieldset>

            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void handleLoadBrokerOrders()}
              disabled={ordersLoading}
            >
              <RefreshCw size={14} aria-hidden="true" />
              {ordersLoading ? '주문 조회 중...' : '주문 내역 새로고침'}
            </button>
          </div>

          {brokerOrders.length === 0 ? (
            <p style={{ fontSize: '0.88rem', color: 'var(--text-muted)' }}>
              조회된 {orderStatusFilter === 'OPEN' ? '미체결' : '체결·종료'} 주문이 없습니다.
            </p>
          ) : (
            <div
              tabIndex={0}
              role="region"
              aria-labelledby={`${uid}-broker-orders-cap`}
              className="table-wrapper"
            >
              <table
                className="data-table"
                style={
                  {
                    '--label-2': '"종목"',
                    '--label-3': '"구분/유형"',
                    '--label-4': '"주문/체결수량"',
                    '--label-5': '"주문단가"',
                    '--label-6': '"상태/취소"',
                  } as React.CSSProperties
                }
              >
                <caption id={`${uid}-broker-orders-cap`}>
                  토스증권 계좌 {orderStatusFilter === 'OPEN' ? '미체결' : '체결·종료'} 주문 내역
                </caption>
                <thead>
                  <tr>
                    <th scope="col">주문번호</th>
                    <th scope="col">종목</th>
                    <th scope="col">구분 · 유형</th>
                    <th scope="col" className="num">주문 / 체결</th>
                    <th scope="col" className="num">주문단가</th>
                    <th scope="col">상태 · 관리</th>
                  </tr>
                </thead>
                <tbody>
                  {brokerOrders.map((ord) => (
                    <tr key={ord.order_id || ord.client_order_id}>
                      <th scope="row">{ord.order_id || '-'}</th>
                      <td>
                        <strong>{ord.symbol}</strong> {ord.name !== ord.symbol ? ord.name : ''}
                      </td>
                      <td>
                        {ord.side} · {ord.order_type}
                      </td>
                      <td className="num">
                        {ord.order_amount ? `$${ord.order_amount}어치` : `${ord.quantity}주`} / <strong>{ord.filled_quantity}주</strong>
                      </td>
                      <td className="num">
                        {ord.price > 0 ? ord.price.toLocaleString('ko-KR') : '시장가'}
                        {ord.average_filled_price ? ` (평균 체결 ${ord.average_filled_price.toLocaleString('ko-KR')})` : ''}
                      </td>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                          <span className="badge">{ord.status}</span>
                          {orderStatusFilter === 'OPEN' && ord.order_id && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              style={{ color: 'var(--negative)', borderColor: '#fca5a5' }}
                              disabled={cancelingId === ord.order_id}
                              onClick={() => void handleCancelBrokerOrder(ord.order_id)}
                            >
                              <XCircle size={13} aria-hidden="true" />
                              {cancelingId === ord.order_id ? '취소 중...' : '주문 취소'}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </dialog>
  );
}
