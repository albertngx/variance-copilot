---
id: question
version: 2
owner: Albert Navarro
changelog:
  - version: 1
    date: 2026-11-22
    change: First version; the user turn of a Q&A run with its scope context (SPEC §12.3).
  - version: 2
    date: 2026-11-29
    change: Adds the last closed period, the year's budget and latest forecast, and the defaults they set (M3-10).
---

$question

Context for this question:
- Company codes in your scope: $company_codes
- Data as of: $as_of
- Last closed period: FY$fiscal_year P$period (fiscal_year $fiscal_year, period $period_number). Every period up to and including it is closed and final; only later periods are open and preliminary.
- Budget for FY$fiscal_year: $budget
- Latest forecast for FY$fiscal_year: $latest_forecast

Unless the question says otherwise, "year to date" means FY$fiscal_year P01 to P$period with view YTD, a single month (such as "in June") means that period with view MTD, "budget" means $budget and "forecast" means $latest_forecast.
