import React, { useEffect, useId, useState } from 'react';
import type { CurrencyCode } from './types';

export type KrwUnit = 'WON' | 'MAN' | 'EOK';
export type UsdUnit = 'USD' | 'K_USD';
export type AmountUnit = KrwUnit | UsdUnit;

const UNIT_MULTIPLIER: Record<AmountUnit, number> = {
  WON: 1,
  MAN: 10_000,
  EOK: 100_000_000,
  USD: 1,
  K_USD: 1_000,
};

const UNIT_CURRENCY: Record<AmountUnit, CurrencyCode> = {
  WON: 'KRW',
  MAN: 'KRW',
  EOK: 'KRW',
  USD: 'USD',
  K_USD: 'USD',
};

export function formatHumanAmount(val: number, currency: CurrencyCode): string {
  if (!Number.isFinite(val) || val === 0) {
    return currency === 'KRW' ? '0원' : '$0';
  }
  const sign = val < 0 ? '-' : '';
  const abs = Math.abs(val);

  if (currency === 'KRW') {
    const rounded = Math.round(abs);
    const eok = Math.floor(rounded / 100_000_000);
    const remAfterEok = rounded % 100_000_000;
    const man = Math.floor(remAfterEok / 10_000);
    const won = remAfterEok % 10_000;

    const parts: string[] = [];
    if (eok > 0) parts.push(`${eok.toLocaleString('ko-KR')}억`);
    if (man > 0) parts.push(`${man.toLocaleString('ko-KR')}만`);
    if (won > 0 || parts.length === 0) parts.push(`${won.toLocaleString('ko-KR')}`);
    return `${sign}${parts.join(' ')}원`;
  }

  if (abs >= 1_000_000) {
    return `${sign}$${(abs / 1_000_000).toLocaleString('en-US', { maximumFractionDigits: 2 })}M`;
  }
  if (abs >= 10_000) {
    return `${sign}$${(abs / 1_000).toLocaleString('en-US', { maximumFractionDigits: 1 })}K`;
  }
  return `${sign}$${abs.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
}

function toUnitAmount(baseAmount: number, baseCur: CurrencyCode, unit: AmountUnit, fxRate: number): number {
  const unitCur = UNIT_CURRENCY[unit];
  let amountInUnitCur = baseAmount;
  if (baseCur === 'USD' && unitCur === 'KRW') {
    amountInUnitCur = baseAmount * fxRate;
  } else if (baseCur === 'KRW' && unitCur === 'USD') {
    amountInUnitCur = fxRate > 0 ? baseAmount / fxRate : baseAmount;
  }
  return amountInUnitCur / UNIT_MULTIPLIER[unit];
}

function fromUnitAmount(scaledVal: number, targetBaseCur: CurrencyCode, unit: AmountUnit, fxRate: number): number {
  const unitCur = UNIT_CURRENCY[unit];
  const rawInUnitCur = scaledVal * UNIT_MULTIPLIER[unit];
  let inBase = rawInUnitCur;
  if (unitCur === 'KRW' && targetBaseCur === 'USD') {
    inBase = fxRate > 0 ? rawInUnitCur / fxRate : rawInUnitCur;
  } else if (unitCur === 'USD' && targetBaseCur === 'KRW') {
    inBase = rawInUnitCur * fxRate;
  }
  return targetBaseCur === 'KRW' ? Math.round(inBase) : Math.round(inBase * 100) / 100;
}

function formatScaledNumber(baseAmount: number, baseCur: CurrencyCode, unit: AmountUnit, fxRate: number): string {
  const scaled = toUnitAmount(baseAmount, baseCur, unit, fxRate);
  if (!Number.isFinite(scaled)) return '0';
  const isInt = Math.abs(scaled - Math.round(scaled)) < 1e-4;
  if (isInt) {
    return Math.round(scaled).toLocaleString('ko-KR');
  }
  return scaled.toLocaleString('ko-KR', { maximumFractionDigits: 2 });
}

interface MoneyInputProps {
  label: string;
  name: string;
  value: number;
  currency: CurrencyCode;
  fxRate?: number;
  defaultKrwUnit?: KrwUnit;
  onChange: (newBaseAmount: number) => void;
  onCurrencyChange?: (nextCurrency: CurrencyCode) => void;
}

export function MoneyInput({
  label,
  name,
  value,
  currency,
  fxRate = 1380,
  defaultKrwUnit = 'MAN',
  onChange,
  onCurrencyChange,
}: MoneyInputProps) {
  const id = useId();
  const [unit, setUnit] = useState<AmountUnit>(currency === 'KRW' ? defaultKrwUnit : 'USD');
  const [text, setText] = useState<string>(() =>
    formatScaledNumber(value, currency, currency === 'KRW' ? defaultKrwUnit : 'USD', fxRate),
  );
  const [isFocused, setIsFocused] = useState(false);

  // Sync unit when external currency changes
  useEffect(() => {
    const unitCur = UNIT_CURRENCY[unit];
    if (unitCur !== currency) {
      const nextUnit: AmountUnit = currency === 'KRW' ? defaultKrwUnit : 'USD';
      setUnit(nextUnit);
      setText(formatScaledNumber(value, currency, nextUnit, fxRate));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currency]);

  // Sync displayed text when external value changes while not actively typing
  useEffect(() => {
    if (!isFocused) {
      setText(formatScaledNumber(value, currency, unit, fxRate));
    }
  }, [value, currency, unit, fxRate, isFocused]);

  const handleUnitChange = (nextUnit: AmountUnit) => {
    const nextUnitCur = UNIT_CURRENCY[nextUnit];
    setUnit(nextUnit);
    if (nextUnitCur !== currency && onCurrencyChange) {
      onCurrencyChange(nextUnitCur);
    } else {
      setText(formatScaledNumber(value, currency, nextUnit, fxRate));
    }
  };

  const handleTextChange = (raw: string) => {
    const cleaned = raw.replace(/[^\d.,]/g, '');
    setText(cleaned);
    const numericStr = cleaned.replace(/,/g, '');
    if (numericStr === '' || numericStr === '.') {
      onChange(0);
      return;
    }
    const parsed = Number(numericStr);
    if (Number.isFinite(parsed) && parsed >= 0) {
      onChange(fromUnitAmount(parsed, currency, unit, fxRate));
    }
  };

  const handleBlur = () => {
    setIsFocused(false);
    setText(formatScaledNumber(value, currency, unit, fxRate));
  };

  const krwVal = currency === 'KRW' ? value : value * fxRate;
  const usdVal = currency === 'USD' ? value : fxRate > 0 ? value / fxRate : 0;
  const hintText =
    currency === 'KRW'
      ? `${formatHumanAmount(krwVal, 'KRW')} (₩${Math.round(krwVal).toLocaleString('ko-KR')} · 약 $${Math.round(usdVal).toLocaleString('en-US')})`
      : `${formatHumanAmount(usdVal, 'USD')} (약 ${formatHumanAmount(krwVal, 'KRW')})`;

  return (
    <div className="field">
      <label htmlFor={`${id}-input`}>{label}</label>
      <div className="money-input-group">
        <input
          id={`${id}-input`}
          name={name}
          type="text"
          inputMode="decimal"
          autoComplete="off"
          aria-describedby={`${id}-hint`}
          value={text}
          onFocus={() => setIsFocused(true)}
          onBlur={handleBlur}
          onChange={(e) => handleTextChange(e.target.value)}
        />
        <label htmlFor={`${id}-unit`} className="visually-hidden">
          {label} 자금 단위
        </label>
        <select
          id={`${id}-unit`}
          name={`${name}_unit`}
          className="money-unit-select"
          value={unit}
          onChange={(e) => handleUnitChange(e.target.value as AmountUnit)}
        >
          <optgroup label="원화 (KRW ₩)">
            <option value="WON">원화 (원 ₩)</option>
            <option value="MAN">원화 (만원)</option>
            <option value="EOK">원화 (억원)</option>
          </optgroup>
          <optgroup label="미국 달러 (USD $)">
            <option value="USD">달러 (USD $)</option>
            <option value="K_USD">천 달러 ($K)</option>
          </optgroup>
        </select>
      </div>
      <span id={`${id}-hint`} className="money-hint">
        {hintText}
      </span>
    </div>
  );
}
