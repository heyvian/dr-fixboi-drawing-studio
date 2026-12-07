# Releases

When preparing a public release or a user-requested preview version, use `npm version patch --no-git-tag-version` for fixes and small refinements, `npm version minor --no-git-tag-version` for new features, and `npm version major --no-git-tag-version` for major redesigns or incompatible releases. The npm version hook reads `package.json` and updates the header in `Vmajor.minor.patch` format. Commit the header, package manifest, and lockfile together with the release.

Handle routine repository and release work for the owner, including opening and merging pull requests when repository permissions allow it. Changes to `main` trigger the website and desktop workflows for the affected app code. Follow the runs until the release publishes or GitHub reports a blocker.
