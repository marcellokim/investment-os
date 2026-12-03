"""Deterministic MNF research screen on already-validated adjusted daily bars."""
from decimal import Context, Decimal, localcontext

RULE_VERSION = 'mnf-daily-screen-research-v1'
LOOKBACK = 20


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


def candidate_metrics(stock_csv: bytes, index_csv: bytes, end: int) -> dict:
    with localcontext(Context(prec=38)):
        stock, index = _parse(stock_csv, end), _parse(index_csv, end)
        prior, latest = stock[:-1], stock[-1]
        opening, _, _, close, volume = latest
        prev_close = prior[-1][3]
        sma = sum(bar[3] for bar in prior) / LOOKBACK
        valid_volume = volume > 0 and all(bar[4] > 0 for bar in prior)
        relative_volume = volume * LOOKBACK / sum(bar[4] for bar in prior) if valid_volume else None
        stock_return, index_return = _return(stock), _return(index)
        # Compare exact return ratios by cross multiplication, not rounded display values.
        outperforms = close * index[0][3] > index[-1][3] * stock[0][3]
        reasons = []
        if close <= sma:
            reasons.append('close_not_above_prior_sma')
        if not outperforms:
            reasons.append('not_outperforming_kospi')
        if not valid_volume:
            reasons.append('zero_volume_in_lookback')
            disposition = 'insufficient_data'
        elif len(reasons) == 2:
            disposition = 'screened_out'
        elif reasons:
            disposition = 'watch_only'
        else:
            disposition = 'scenario_draft_candidate'
            reasons.extend(['close_above_prior_sma', 'outperforming_kospi'])
        prior_high, prior_low = max(b[1] for b in prior), min(b[2] for b in prior)
        return {'disposition': disposition, 'reasons': reasons, 'close': str(close),
                'prior_sma': _fmt(sma), 'return_pct': _fmt(stock_return),
                'relative_return_pp': _fmt(stock_return - index_return),
                'relative_volume': _fmt(relative_volume) if relative_volume is not None else None,
                'opening_gap_pct': _fmt((opening / prev_close - 1) * 100),
                'prior_range_high': str(prior_high), 'prior_range_low': str(prior_low),
                'close_above_prior_range': close > prior_high}
