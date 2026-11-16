def test_imports():
    import mafec, z3
    assert mafec.__version__
    s = z3.Solver()
    x = z3.BitVec("x", 8)
    s.add(x + 1 < x)          # overflow de 8 bits é possível
    assert s.check() == z3.sat
