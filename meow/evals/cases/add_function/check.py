def check(ctx):
    proc = ctx.run_python("""
        from mathx import is_prime, square
        assert square(3) == 9
        assert is_prime(2) and is_prime(3) and is_prime(97)
        assert not is_prime(0) and not is_prime(1)
        assert not is_prime(-7) and not is_prime(91)
        print("ok")
    """)
    assert proc.returncode == 0, "is_prime is wrong or missing:\n" + (proc.stderr or proc.stdout)[-400:]
