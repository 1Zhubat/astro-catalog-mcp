"""Independent all-pairs reference, including the seam and the celestial pole."""
import numpy as np
import pytest
from astropy.coordinates import SkyCoord

from astro_catalog.sky import inside, pairs, resolve


def positions(coords):
    return np.array([(i+1, x, y) for i, (x, y) in enumerate(coords)],
                    dtype=[("ROW", "i8"), ("RA", "f8"), ("DEC", "f8")])


@pytest.mark.parametrize("chunk", [1, 2, 100])
@pytest.mark.parametrize("reverse", [False, True])
def test_pairs_against_astropy(chunk, reverse):
    a = positions([(359.99995, 0.), (.00025, 0.), (120., 89.99999), (22., 0.), (9., -85.)])
    b = positions([(.00010, 0.), (300., 89.99999), (22., 1/3600),
                   (22., 1.00001/3600), (9., -85.), (9., -85.)])
    if reverse:
        a, b = a[::-1], b[::-1]
    ca = SkyCoord(a["RA"], a["DEC"], unit="deg")
    cb = SkyCoord(b["RA"], b["DEC"], unit="deg")
    ref = ca[:, None].separation(cb[None, :]).arcsec
    got = [(int(i), int(j), d) for x, y, z in pairs(a, b, 1., chunk)
           for i, j, d in zip(x, y, z)]
    assert sorted((i, j) for i, j, _ in got) == list(zip(*np.where(ref <= 1+1e-9)))
    for i, j, dist in got:
        assert abs(dist-ref[i, j]) < 1e-8
    all_one = resolve(a, b, 1., chunk)
    assert sorted(a["ROW"][all_one.accepted]) == [3, 4]
    nearest = resolve(a, b, 1., chunk, policy="nearest")
    assert nearest.accepted.all()
    assert b["ROW"][nearest.nearest[a["ROW"] == 5]].tolist() == [5]


def test_bounds_and_dilation():
    assert inside([359., 0., 1., 100.], [0.]*4, [359., 1., -1, 1]).tolist() == [True]*3+[False]
    assert inside([359.9999], [0.], [0., 1., -1., 1.], 1.).all()
    assert inside([200.], [89.99999], [0., 1., 89., 90.], 1.).all()
    assert inside([10., 359.], [10., 10.], [0., 360., -10., 20.]).all()
    with pytest.raises(ValueError):
        inside([np.nan], [0.], None)
