# German Credit sample crash test

These figures are copied from `samples/german_credit/results.json`.
That file is the `results.json` emitted by `python scripts/write_results_sample.py`.
Do not edit the numbers by hand.

## Run

- run_id: `run_fd74110856b4fe89`
- engine_version: `0.3.1`
- seed: `20260811`
- input_hash: `eee400b5dd50f29df244942a7c5ec30a7ae74ef8048beaf7a66d80be65c564bb`
- config_hash: `19a27a252c6dd354831564569a3ed8b74dd057fd86c55f92fd5554a04ec9f6d8`
- rows: `1000`
- columns: `21`
- model: `Janus reference model, not your production model`
- chosen: `gradient_boosting`

## Verdicts

- gameability: 81.3% (fail). Interval 77.0% to 86.0%. watch at or above 5.0%, fail at or above 20.0%. Rejections flipped by a plausible change
- invariance: 3.1% (watch). Interval 2.6% to 3.8%. watch at or above 2.0%, fail at or above 10.0%. Largest share of decisions that move when one protected column changes
- group_fairness: 67.2% (fail). Interval 56.4% to 78.6%. watch below 90.0%, fail below 80.0%. Lowest disparate-impact ratio among groups large enough to rank
- proxy: 0.790 (watch). Interval 0.701 to 0.862. watch at or above 0.700, fail at or above 0.800. Highest cross-validated AUC for recovering a protected column

## Model scores

- logistic AUC: 0.788
- gradient_boosting AUC: 0.783
- threshold: 0.6001522903591981
- approval_rate: 0.7

## Families

### data_checks

- status: ok
- positive_rate_text: 70.0%

### proxy

- status: ok
- ci_text: 0.701 to 0.862
- max_auc_text: 0.790

### group_fairness

- status: ok
- ci_text: 56.4% to 78.6%
- worst_ratio_text: 67.2%
- comparison_text: approved 53.0% vs 78.9% while the positive outcome is 59.1% vs 76.9%

### calibration

- status: ok
- ece_text: 0.0784
- brier_text: 0.135

### invariance

- status: ok
- ci_text: 2.6% to 3.8%
- max_change_rate_text: 3.1%

### gameability

- status: ok
- flip_rate_text: 81.3%
- ci_text: 77.0% to 86.0%
- median_cost_text: 3.000
- n_sampled: 300
- n_flipped: 244

## Limitations

- Model option: Janus reference model, not your production model
- AUC is computed on the held-out split. Scores on the training rows are in-sample. Protected columns were available to this model.
- Groups with fewer than 30 rows are flagged and not ranked.
- No share link: this server has no authentication.
