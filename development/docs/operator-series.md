# Operator qualification series

The complete [Polygon operator](../polygon/src/main/README.md) ships in this source tree.
No separate repository, chat or daemon is required. The optional --dashboard
override selects an installed operator directory. Always reuse the existing
--root and its queue.sqlite3. Do not post standalone notices on that stand.
Standalone installations use the [local board](launch-dashboard.md)
without Polygon.

From the product source checkout, with the owner's authorization covering
the entire series, supply a fresh single-start request and its pinned
inputs. Keep the order, executor, runtime and original authority available.

```powershell
python -B tools/polygon_series.py --root C:/TestStand --request C:/Cases/vr/request.json --attempts 3
```

The script uses the selected Polygon queue. It checks competing work again
before every registration. A retry has a new ID, the original deadline,
one possible launch and linked accounting. An unknown prior total stays
unknown. Each previous packet is independently checked and released before
another attempt. Changed inputs, a pending native recovery, a live game,
or another request with priority prevent a new launch. Operator input and
gameplay assertions are never replayed by this policy.

Read the per-attempt reviews and summary in the adjacent
`<request stem>-attempts` directory. Preserve failed packets. A released
reservation indicates the stand can be scheduled again, independently
of the result of the scenario. A missing terminal result needs recovery
before another attempt. Never force-reset the queue as part of a series.
