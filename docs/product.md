# Product contract

JTBD: When I must travel on a particular date, monitor eligible fares on my behalf, identify a sensible buying opportunity and notify me on Telegram, so I can book without manually checking.

P0: fixed origin, destination and departure date; one adult economy; optional non-stop and target INR; explicit booking deadline; show lowest eligible provider fare, observation time and history; Telegram alert with exact date, fare, carrier and reason; manual booked action terminates monitoring. Never change travel date to improve price. No guarantee of absolute lowest market or future fare.

Decision policy: (1) target met; (2) fresh observed fare falls at least 10% and INR 300 below previous observed low; (3) booking deadline reached. Otherwise keep hunting. Thresholds are initial hypotheses, not learned predictions. Initial alert only for target or deadline. Alerts are deduplicated by event; delivery is at-least-once because Telegram may accept a send before local acknowledgment. A provider failure or no offers is not a zero-price observation. Price links open a search, not confirmed inventory. On booking deadline, monitoring ends after a successful check; if quota/provider prevents a check, status indicates a missed deadline.

Release gates:
- Verify exposed credentials revoked and legacy deployments stopped.
- Confirm flight provider terms, India coverage, quota and currency.
- Run CI tests and test local demo without keys.
- Test real provider and private Telegram end-to-end with operator consent.
- Validate historical model on recent data; collect permissioned longitudinal observations.
- Train calibrated drop classifier and quantile forecasts; compare against immediate booking, fixed lead-time, and observed-low heuristics on chronological holdout. Track buying regret, coverage, Brier score and missed deadlines.
- Hosted scheduler/database, authentication and per-user quota isolation before public launch.
