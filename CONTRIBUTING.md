# Contributing

Issues and pull requests are welcome.

```powershell
python -m pip install -r requirements.txt
```

```powershell
python -m unittest discover tests
```

- Keep it small: standard library plus psutil, no build step.
- Sanguine must work without administrator rights.
- A new setting needs input validation in `apply_setting` and a test for bad values.
- Say which PC you tested on.
