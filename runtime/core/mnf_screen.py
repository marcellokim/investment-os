"""Deterministic MNF research screen on already-validated adjusted daily bars."""
from datetime import date
from decimal import Context, Decimal, InvalidOperation, localcontext
import re

from runtime.core.mnf_structure import analyze_daily_structure

RULE_VERSION = 'mnf-daily-screen-research-v1'
STAGE1_RULE_VERSION = 'mnf-daily-screen-research-v2'
LOOKBACK = 20
MAX_DAILY_BYTES = 32768
_DAY = re.compile(r'[0-9]{8}')
_PRICE = re.compile(r'[0-9]{1,13}(?:\.[0-9]{1,6})?')
_VOLUME = re.compile(r'[0-9]{1,16}')


def validate_daily_csv(series: bytes) -> list[str]:
    """Validate KIS daily CSV rows (YYYYMMDD,O,H,L,C,V) and return strictly increasing dates."""
    if not isinstance(series, (bytes, bytearray)) or not 0 < len(series) <= MAX_DAILY_BYTES:
        raise ValueError('invalid daily CSV size')
    dates: list[str] = []
    for line in bytes(series).removesuffix(b'\n').decode('ascii').split('\n'):
        fields = line.split(',')
        if len(fields) != 6:
            raise ValueError('invalid daily row width')
        day, open_, high, low, close, volume = fields
        if not _DAY.fullmatch(day) or date.fromisoformat(day).weekday() >= 5:
            raise ValueError('invalid trading date')
        prices = (open_, high, low, close)
        if not all(_PRICE.fullmatch(x) for x in prices) or not _VOLUME.fullmatch(volume):
            raise ValueError('invalid numeric field')
        o, h, low_, c = map(Decimal, prices)
        if not 0 < low_ <= min(o, c) <= max(o, c) <= h:
            raise ValueError('invalid OHLC')
        if dates and day <= dates[-1]:
            raise ValueError('duplicate or unordered date')
        dates.append(day)
    return dates


def parse_min_turnover(value: Decimal | str | int | None) -> Decimal | None:
    if value is None:
        return None
    if type(value) is bool or not isinstance(value, (Decimal, str, int)):
        raise ValueError('min_avg_turnover_krw must be finite and nonnegative')
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('min_avg_turnover_krw must be finite and nonnegative') from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError('min_avg_turnover_krw must be finite and nonnegative')
    return parsed


def _parse_exclusions(values) -> list[str]:
    if not isinstance(values, (list, tuple, set, frozenset)):
        raise ValueError('forced_exclusions must be a sequence of strings')
    cleaned: list[str] = []
    for flag in values:
        if not isinstance(flag, str):
            raise ValueError('forced_exclusions entries must be strings')
        stripped = flag.strip()
        if stripped and stripped not in cleaned:
            cleaned.append(stripped)
    return cleaned


def _parse(csv: bytes, end: int):
    # Caller validated the whole CSV and common session dates before taking a slice.
    return [tuple(Decimal(field.decode('ascii')) for field in line.split(b',')[1:])
            for line in csv.splitlines()[end - LOOKBACK:end + 1]]


def _return(bars):
    return (bars[-1][3] / bars[0][3] - 1) * 100


def _fmt(value):
    return f'{value:.4f}'


def market_metrics(index_csv: bytes, end: int) -> dict:
    with localcontext(Context(prec=38)):
        index = _parse(index_csv, end)
        return {'return_pct': _fmt(_return(index)),
                'trend_vs_prior_sma': 'above' if index[-1][3] > sum(b[3] for b in index[:-1]) / LOOKBACK
                else 'at_or_below'}


def candidate_metrics(
    stock_csv: bytes,
    index_csv: bytes,
    end: int,
    *,
    min_avg_turnover_krw: Decimal | str | int | None = None,
    forced_exclusions: list[str] | tuple[str, ...] = (),
    extended: bool | None = None,
    turnover_by_day: dict[str, int] | None = None,
    include_structure: bool = False,
) -> dict:
    with localcontext(Context(prec=38)):
        exclusions = _parse_exclusions(forced_exclusions)
        min_turnover = parse_min_turnover(min_avg_turnover_krw)
        if extended is None:
            extended = min_turnover is not None or bool(exclusions) or include_structure or turnover_by_day is not None
        stock, index = _parse(stock_csv, end), _parse(index_csv, end)
        prior, latest = stock[:-1], stock[-1]
        opening, _, _, close, volume = latest
        prev_close = prior[-1][3]
        sma = sum(bar[3] for bar in prior) / LOOKBACK
        valid_volume = volume > 0 and all(bar[4] > 0 for bar in prior)
        relative_volume = volume * LOOKBACK / sum(bar[4] for bar in prior) if valid_volume else None

        stock_days_prior = [line.split(b',')[0].decode('ascii') for line in stock_csv.splitlines()[end - LOOKBACK:end]]
        if (
            isinstance(turnover_by_day, dict)
            and all(isinstance(turnover_by_day.get(d), int) and turnover_by_day[d] >= 0 for d in stock_days_prior)
        ):
            avg_turnover = Decimal(sum(turnover_by_day[d] for d in stock_days_prior)) / LOOKBACK
            turnover_basis = 'provider_acml_tr_pbmn'
        elif valid_volume:
            avg_turnover = sum(bar[3] * bar[4] for bar in prior) / LOOKBACK
            turnover_basis = 'adjusted_close_x_volume_proxy'
        else:
            avg_turnover = None
            turnover_basis = 'unavailable'

        avg_range_pct = sum((bar[1] - bar[2]) / bar[3] * 100 for bar in prior) / LOOKBACK
        stock_return, index_return = _return(stock), _return(index)
        # Compare exact return ratios by cross multiplication, not rounded display values.
        outperforms = close * index[0][3] > index[-1][3] * stock[0][3]
        reasons = []
        base_failures = 0
        if close <= sma:
            reasons.append('close_not_above_prior_sma')
            base_failures += 1
        if not outperforms:
            reasons.append('not_outperforming_kospi')
            base_failures += 1
        if exclusions:
            reasons.extend(f'forced_exclusion:{flag}' for flag in exclusions)
        below_liquidity = min_turnover is not None and avg_turnover is not None and avg_turnover < min_turnover
        if below_liquidity:
            reasons.append('below_min_liquidity')
        if not valid_volume:
            reasons.append('zero_volume_in_lookback')
        if exclusions:
            disposition = 'screened_out'
        elif not valid_volume:
            disposition = 'insufficient_data'
        elif below_liquidity:
            disposition = 'screened_out'
        elif base_failures == 2:
            disposition = 'screened_out'
        elif base_failures == 1:
            disposition = 'watch_only'
        else:
            disposition = 'scenario_draft_candidate'
            reasons.extend(['close_above_prior_sma', 'outperforming_kospi'])
        prior_high, prior_low = max(b[1] for b in prior), min(b[2] for b in prior)
        result = {'disposition': disposition, 'reasons': reasons, 'close': str(close),
                  'prior_sma': _fmt(sma), 'return_pct': _fmt(stock_return),
                  'relative_return_pp': _fmt(stock_return - index_return),
                  'relative_volume': _fmt(relative_volume) if relative_volume is not None else None,
                  'opening_gap_pct': _fmt((opening / prev_close - 1) * 100),
                  'prior_range_high': str(prior_high), 'prior_range_low': str(prior_low),
                  'close_above_prior_range': close > prior_high}
        if extended:
            distance_from_high = (close / prior_high - 1) * 100
            range_position = ((close - prior_low) / (prior_high - prior_low) * 100
                              if prior_high > prior_low else None)
            result.update({
                'avg_turnover_krw_20d': _fmt(avg_turnover) if avg_turnover is not None else None,
                'turnover_basis': turnover_basis,
                'avg_range_pct_20d': _fmt(avg_range_pct),
                'distance_from_prior_high_pct': _fmt(distance_from_high),
                'range_position_pct': _fmt(range_position) if range_position is not None else None,
                'forced_exclusions': exclusions,
            })
        if include_structure:
            result['structure'] = analyze_daily_structure(
                stock_csv, end, turnover_by_day=turnover_by_day,
            )
        return result
