# Contributing

Issues and pull requests are welcome.

```powershell
python -m pip install -r requirements.txt
```

```powershell
python -m unittest discover tests
```

```powershell
powershell -ExecutionPolicy Bypass -File tests\run-cooling-tests.ps1
```

On Linux: `python3 -m unittest discover linux/tests`

- Keep it small: standard library plus psutil, no build step.
- The dashboard must work without administrator rights. Anything that needs them goes in the helper,
  with a fixed name and a checked value.
- A new setting needs input validation in `apply_setting` or the helper's `Set`, and a test for bad values.
- Say which PC you tested on.
