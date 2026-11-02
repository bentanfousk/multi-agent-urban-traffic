# UT-03 Checkpoint 5 modeling protocol

Declared before the Checkpoint 5 validation comparison. The official test split is not scored.

## Data and folds

- Train on `quality_status == clean` in the 12 official training runs only.
- Evaluate hyperparameters in three deterministic folds. Fold 0 holds out seed 42,
  fold 1 seed 43, fold 2 seed 44; each holds one run from every scenario.
- The accepted `FeatureBuilder` is deterministic and stateless. Construct its two
  approved matrices once; no fitted transformation uses data outside a fold.
- Optimize mean fold MAE; use mean fold RMSE, then candidate order, as tie breakers.
  Each scenario has the same number of observations in every fold.

## Fixed search budget

Exactly three predeclared parameter combinations per algorithm and feature set,
with three folds each (36 CV fits total). No validation-driven search expansion.
Random seed 42; Random Forest uses two threads; HGB early stopping is disabled to
avoid an additional random internal split. All other sklearn settings are defaults.

| ID | Algorithm | Parameters |
|---|---|---|
| rf_1 | Random Forest | `n_estimators=64, max_depth=12, min_samples_leaf=2, max_features=0.7` |
| rf_2 | Random Forest | `n_estimators=96, max_depth=18, min_samples_leaf=1, max_features=1.0` |
| rf_3 | Random Forest | `n_estimators=80, max_depth=16, min_samples_leaf=4, max_features=0.7` |
| hgb_1 | Histogram Gradient Boosting | `max_iter=100, learning_rate=0.10, max_leaf_nodes=31, min_samples_leaf=20, l2_regularization=0` |
| hgb_2 | Histogram Gradient Boosting | `max_iter=160, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=30, l2_regularization=0.1` |
| hgb_3 | Histogram Gradient Boosting | `max_iter=120, learning_rate=0.08, max_leaf_nodes=15, min_samples_leaf=40, l2_regularization=1` |

This paired grid spans model size, tree complexity, smoothing and feature
subsampling without an expensive Cartesian search. It is a limited search,
not proof of global optimality.

## Provisional selection rule

1. Require an ML candidate to improve on persistence in overall validation
   MAE, high-scenario MAE and peak-12 MAE. If none does, recommend persistence.
2. Take the lowest overall validation MAE among eligible ML candidates. Treat
   candidates within 2% of that MAE as practically tied for this checkpoint.
3. Within that band, prefer lower high-scenario and peak-12 MAE and less
   negative peak bias. A materially worse peak result (>10% above the best
   eligible peak-12 MAE) is not acceptable for a small overall gain.
4. If congestion results are similarly close, prefer the no-signal candidate
   because adaptive UT-04 signals will leave the fixed-time training support.
   Then consider CV fold spread, four-lane inference latency, and simplicity.

Cycle lag is reported as a fixed-time diagnostic, not a deployment guarantee.
The recommendation remains provisional until Checkpoint 6 error analysis.
