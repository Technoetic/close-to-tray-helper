# Contributing

Issues and pull requests are welcome, in English or Korean. **한국어로 써도 됩니다.** Please report a security problem [privately](SECURITY.md#reporting-a-problem).

## Before you change something

- The helper is one file, [`close-to-tray.ps1`](close-to-tray.ps1). Its PowerShell part handles options and settings, its C# part does the work. Windows PowerShell 5.1 compiles the C# at every start, so only C# 5 is available. The file is plain ASCII; Korean text is written as `\uXXXX`.
- [How it works](docs/HOW-IT-WORKS.md) describes what the helper is meant to do. If you change a number, an option or a menu text, the tests name the document that still has the old one.
- Every behaviour has a test that fails without it. When you add one, add a line to [`tests/broken_copies.py`](tests/broken_copies.py) that breaks it.
- The tests in [`tests/desktop`](tests/desktop/) move the mouse, change the clock and restart Explorer. Leave them to GitHub Actions, or use a virtual machine.

```powershell
python -m unittest discover -s tests -v
python tests/broken_copies.py
```

A pull request can be merged when the check **Windows unit tests and release bundle check** has passed. It passes only if every other job did.

## Making a release

1. Set `$HelperVersion` in `close-to-tray.ps1`. Bring both READMEs (installation, check of the download, changes) and the table in `SECURITY.md` to the same version; the tests compare them. Merge this like any other change.
2. In a clean checkout of `main`, build the two files with Python 3.12. The build stops if the tag does not fit the version or already names another commit, if a file is not committed, or with another Python version.

   ```powershell
   python tools/build_release_zip.py --tag v1.2.3 --out dist
   ```

3. Wait until the CI run of that commit on `main` has passed. Its last job prints the SHA-256 of its own build, which must be the one in `dist/SHA256SUMS.txt`. Compare it now: a `v…` tag can never be moved or deleted. Then tag the commit, push the tag, and compare once more with the CI run of the tag.
4. Create the release **as a draft** and attach both files. Read it once more: after publishing, nobody can change or replace anything. A fault then needs a new version.
5. Publish, and check it like a user: `gh release verify`, download, and `install.cmd -Restart` over the version before.
