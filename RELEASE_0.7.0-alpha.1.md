# Folio v0.7.0-alpha.1

This patch targets v0.6.3. Apply it from the repository root on a clean test branch. Keep your usual backup and use a demo database first. This prerelease does not require database migrations or new dependencies.

```sh
git apply --check ~/Downloads/folio-v0.7.0-alpha.1.patch &&
git apply ~/Downloads/folio-v0.7.0-alpha.1.patch
node --test tests/*.test.js
.venv/bin/python -m unittest discover -s tests
```

Restart the test server and hard refresh. Check your existing routes and bookmarks, switch themes, toggle Scramble, and collapse the desktop sidebar. The width preference is stored in folio.compact in the current browser. On narrow screens scroll the navigation horizontally.

| Main destination | Section navigation |
| --- | --- |
| Overview | Original dashboard |
| Transactions | Register, Rules |
| Accounts | All accounts |
| Planning | Paycheck, Budgets |
| Bills & Payments | Bills, Recurring, Payments |
| Reports | Original reports |
| Settings | Data & settings |

Paycheck opens the full existing Planning page, including savings, debt and history. The prototype dashboard, transaction drawer and staged planner are outside this foundation release. No financial logic changed. The only Python application edit is the version string.

Before committing, reverse the patch with `git apply -R --check ~/Downloads/folio-v0.7.0-alpha.1.patch && git apply -R ~/Downloads/folio-v0.7.0-alpha.1.patch`. After committing, revert the dedicated commit. Restart and refresh after rollback.
