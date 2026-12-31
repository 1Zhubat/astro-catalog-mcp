"""Force a secondary tree boundary while keeping the analytic reference simple."""
import numpy as np
from astro_catalog.sky import resolve


def test_multi_tree_counts_and_order():
    n = 510_000
    dtype = [("ROW", "i8"), ("RA", "f8"), ("DEC", "f8")]
    # Neighbouring rows are 1.8 arcsec apart at Dec=0.
    primary = np.zeros(n, dtype=dtype)
    primary["ROW"] = np.arange(1, n+1)
    primary["RA"] = np.arange(n)*0.0005
    aux = np.concatenate([primary, primary[:2]])
    # Rows 1 and 2 have one counterpart in each independent secondary tree.
    for block, other in [(64000, aux), (20000, aux[::-1])]:
        r = resolve(primary, other, radius=1, chunk=block)
        assert not r.accepted[:2].any() and r.accepted[2:].all()
        assert r.count.sum() == n+2 and np.all(r.count[:2] == 2)
        assert r.ambiguous.sum() == 2
        assert np.all(r.reverse == 1)
        np.testing.assert_array_equal(other["ROW"][r.nearest], primary["ROW"])
        assert np.max(r.distance[2:]) == 0
