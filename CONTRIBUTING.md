# Contributing

Thanks for helping with Weather Lookup. This is a small personal project, so
issues and small pull requests are the easiest to review. For anything large,
open an issue first to agree on the approach.

## Set up

The project needs Python 3.13 and Node 20 or later. The [README](README.md#quick-start)
covers running the app; for development, also install the dev tools:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

## Branches and pull requests

- Branch from `dev`, and open the pull request into `dev`. `dev` is merged
  into `main`, which deploys to the live site. Don't target `main`.
- Keep a pull request to one change, and describe what it changes and how it was
  checked. Add a screenshot for anything visible.

## Checks

CI runs all of these on every pull request. Run them before pushing:

```bash
python -m pytest --cov                    # fails under 95% coverage
ruff check .
node --test "tests/js/*.test.mjs"
cd tests/typecheck && npm ci && npx tsc -p .
cd tests/e2e && npm ci && npx playwright install chromium && npx playwright test
```

The tests mock every provider, so they run offline. After changing glass, map,
marker or border colours, also run the slow contrast check:
`CONTRAST=1 npx playwright test contrast` from `tests/e2e`.

## House rules

- **Keep the CSP strict.** No inline `<script>` or `<style>`, no `style=`
  attributes, and nothing loaded from other sites. Self-host any font or image.
  Set dynamic values from JavaScript with `el.style.setProperty("--var", …)`.
- **No build step.** The front end is plain ES modules in `public/static/`,
  type-checked from JSDoc. Don't add bundlers or put config files under
  `public/` (everything there is served).
- **Use design tokens.** Add a token to `dashboard.css` and
  [`docs/design-system.md`](docs/design-system.md) before using a value a
  second time; don't hard-code colours in components.
- **Accessibility is required.** WCAG 2.1 AA: 4.5:1 text contrast, 44 px touch
  targets, a visible focus ring, and keyboard support. See
  [`docs/design-handoff.md`](docs/design-handoff.md).
- **Validate provider data.** New fields from a provider go through
  `app/api_contracts.py`, with tests for what it accepts and rejects.
- **Keep dependency versions in sync.** `requirements.txt` and
  `pyproject.toml` must list the same versions (a test checks this).
- **Update the docs with the code.** Change the README with any change to an
  endpoint, setting or behaviour, and [PRIVACY.md](PRIVACY.md) with any change
  to what data is collected, sent to a provider, or stored in the browser.

## License

Contributions are released under the [MIT license](LICENSE) that covers this
project.
