# futu-quant-bot

[中文首页](README.md) · [Architecture](docs/architecture.md) · [All 90 runs](docs/research/results.md) · [Contributing](CONTRIBUTING.md)

An experimental Python project for studying US equity strategies with Futu OpenD. Follow a signal from a completed bar through risk checks, order handling and account equity. Live trading is unsupported.

## What did trading costs change?

The five-minute SMA 5/20 strategy filled 4,471 orders over 999 AAPL sessions. It gained 2.25% before costs and lost 40.60% with a $0.50 fee and two basis points of slippage per fill. With hourly signals, the same cost assumptions produced 319 fills and a 6.02% gain.

![Cumulative account returns across six strategies and five signal intervals](docs/assets/returns-1.svg)

Each run started with $10,000 and traded ten shares at a time. All 90 runs used the same 77,562 regular-session bars from January 2023 through December 24, 2026. HOLD uses the same entry rule across columns. These in-sample results assume full fills on a limit touch in the next five-minute window and exclude dividends. Different strategies have different exposure. Past returns do not establish future performance.

Open [the interactive study](docs/research/aapl.html) locally to explore three cost scenarios, compare drawdowns and inspect monthly returns. The report and detailed guides are in Chinese.

## Does quarterly MACD tuning help?

Across eleven independent 63-session windows, choosing among 245 parameter sets using the prior 252 sessions beat the default in five windows. Mean returns were 1.15% for rolling selection and 1.43% for fixed parameters. The same AAPL sample informed the study design. [Study notes](docs/research/macd.md) · [Parameter grid](docs/assets/macd-grid.svg)

[Study 03](docs/research/regimes.md) groups daily P&L by prior trend and volatility for six strategies. Labels use only previous closes and never feed into order decisions.

[Study 04](docs/research/market.md) compares SPY and QQQ as reference series, then replays AAPL with a filter on new entries.

[Study 10](docs/research/stress.md) tests trading costs, execution delays and tail losses using circular block resampling.

[Study 09](docs/research/sensitivity.md) maps sensitivity across 25 fixed policies and nine rolling windows over the same 504 sessions.

[Study 08](docs/research/walk.md) compares rolling policy selection with fixed rules, equal weights and SPY over 11 walk-forward windows.

[Study 07](docs/research/confirmation.md) compares confirmation delays and sideways exposure across four risk policies.

[Study 06](docs/research/risk.md) compares SPY-based exposure changes with a fixed 70% allocation across two historical periods.

[Study 05](docs/research/portfolio.md) compares equal and inverse-volatility weights in a shared cash account against SPY buy-and-hold.

## Try a synthetic round trip

On macOS with uv and Python 3.12, run from the repository root.

```bash
uv sync --locked
uv run python examples/offline_demo.py
uv run python -m pytest -q
```

The demo uses no brokerage account, local database or OpenD. The buy signal appears at 11:15 New York time and fills at 11:20. The exit fills at 11:30. The two fills cost $0.50 in total and the final net change is −$2.50.

## Research and execution

- Use [doctor and fetch](docs/getting-started.md) with a locally installed and signed-in OpenD. After downloading data, use [replay and report](docs/backtesting.md) offline.
- Offline research includes parameter grids, chronological holdouts, walk-forward validation and three fill models.
- Online observation is read-only. Only explicitly enabled paper mode can submit or cancel simulated orders. It is limited to US.AAPL, one share and the five-minute SMA 5/20 strategy. End-to-end broker fill, cancellation and restart checks remain pending.

[MIT](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Security](SECURITY.md)
