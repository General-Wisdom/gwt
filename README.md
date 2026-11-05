# Git Worktree Tool (gwt)

(this is very new untested code -- please report bugs)

An opinionated tool for rapidly working in git worktrees. `gwt` works like `git switch` but automatically manages worktrees. It makes it fast and easy to:

- See your worktrees as a stacked-PR tree (the default)

  `gwt` or `gwt tree`

- See all existing branch+worktrees as a flat list

  `gwt list` or `gwt ls`

- Fuzzy-find a worktree and switch to it

  `gwt fz query` or `gwt f query`

  Opens an interactive picker of the worktrees matching `query`; Enter switches
  to the highlighted one. Shift+Tab changes what Enter does.

- Switch to a branch+worktree [in the current repo]

  `gwt switch branch-name` or `gwt s branch-name` 
  
  This command:
  - Switches to existing worktree if it exists
  - Creates worktree for existing local branch (and runs post-create commands)
  - Auto-tracks remote branches (with --guess, enabled by default)
  - Shows helpful error if branch doesn't exist
  
  (supports tab completion of ALL branches: worktrees, local, and remote)

- Create a new branch+worktree [in the current repo]

  `gwt switch -c branch-name` or `gwt s -c branch-name`
  
  Additional options:
  - `-C` or `--force-create`: Create branch, resetting if it exists
  - `--from REF`: Start from a specific branch or commit
  - `--no-fetch`: Use a cached remote ref without fetching
  - `--no-guess`: Disable remote branch auto-detection

  By default, a new branch starts from the remote default branch (usually
  `origin/main`). gwt fetches the remote before creating the branch, so a dirty
  or outdated local `main` does not affect the starting commit. If the fetch
  fails, creation stops; `--no-fetch` explicitly permits using the cached ref.
  Repositories without `origin` start from the main worktree's branch.

- Remove a worktree and clean up branches

  `gwt remove branch-name` or `gwt rm branch-name`
  
  The behavior depends on the branch state:
  - **PR merged**: Automatically removes worktree, local branch, and remote branch
  - **Local only** (not pushed): Removes worktree, prompts for local branch deletion
  - **Pushed but PR not merged**: Shows warning, prompts for each deletion
  
  This requires the `gh` CLI for PR status detection.

- Bulk-remove worktrees whose PRs are merged

  `gwt rm --merged`

  Removes worktrees whose GitHub PRs are MERGED, plus their local branches
  (remote branches are left untouched). Dirty or locked worktrees are skipped
  and reported. Use `-p`/`--plan` to preview and `-y`/`--yes` to skip the
  confirmation prompt. Requires the `gh` CLI.

- Garbage-collect stale worktrees

  `gwt gc`

  Runs a clean command (e.g. `just clean`) on worktrees older than `--clean-days`
  (7) and removes ones older than `--delete-days` (28) that are clean and merged.
  Branches whose commits are all reachable from the repository base ref use `--merged-days`
  (28 by default), capped by the ordinary deletion age. Set it to 1 for earlier
  removal of merged branches. Ages measure the latest file modification,
  including build output. The cleaning threshold stays unchanged.
  Use `-p`/`--plan` to preview, `-y` to skip the confirmation prompt.

- Switch to a different repo

  `gwt --repo /some/other/repo.git`

Outside a repository, set `GWT_GIT_DIR` or configure `default_repo` to choose a
default repository. Inside a repository, gwt detects it automatically.

### TODO

- Allow registration of setup scripts for new worktrees (e.g.,
  create `.env` files, install `node`, etc.)

## Background: bare repositories

`gwt` is designed to work with bare repositories and follows a convention for directory
layout to make worktree management easier:

- If your repo is at `/path/to/repo.git` (bare repo)
- Worktrees are stored at `/path/to/repo.gwt/branch-name`

This separation keeps Git's internal data (`.git`) separate from your working files
while maintaining a clear relationship between repositories and their worktrees.

Bare repos are the cleanest way to use worktrees. Clone with `--bare`, then 
set up remote tracking: `cd` into the repo, and run the following
([further reading](https://morgan.cugerone.com/blog/workarounds-to-git-worktree-using-bare-repository-and-cannot-fetch-remote-branches/)).

```bash
git config remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"
```

managing git worktrees with a Bash integration for directory changing.

## Installation

### Automatic Installation

Run the installation script:

```bash
./install.sh
```

This installs `gwt.py` and `gwtlib/` to `$GWT_APPDIR`, `$XDG_DATA_HOME/gwt`,
or `~/.local/share/gwt`, and installs both shell integration files to
`~/.local/bin`. The script prints setup instructions; it does not edit shell
config files, create a repository config, or prompt for a default repository.
The script shows instructions for both Bash/Zsh and Fish; use the section for
the shell you configure, regardless of the `$SHELL` value during installation.
If you install with `GWT_APPDIR` or `XDG_DATA_HOME` set, keep the printed
`GWT_APPDIR` setting in your shell setup before sourcing the integration file.
This lets gwt find the installed Python sources in the same location.

Add the appropriate integration file to your shell setup if you want `gwt` to
change the current directory. Set `GWT_GIT_DIR` there too if you want a default
repository outside a Git checkout:

```bash
source "$HOME/.local/bin/gwt.sh"  # Bash or Zsh
export GWT_GIT_DIR=/path/to/your/repo.git  # Optional
```

```fish
source "$HOME/.local/bin/gwt.fish"
set -gx GWT_GIT_DIR /path/to/your/repo.git  # Optional
```

If `~/.local/bin` is absent from your `PATH`, add it in your shell setup. Open
a new shell or source the integration file to use gwt immediately.

**uv vs python3:**
- gwt prefers running via `uv run --script` for isolation and speed.
- If uv is not available, gwt falls back to Python 3.10+ with the dependencies
  listed in `gwt.py` installed in that Python environment.

### Manual Installation

If you prefer to install manually:

1. Make sure uv or Python 3.10+ with the dependencies listed in `gwt.py` is installed.

2. Create AppDir and copy Python sources:
   ```bash
   mkdir -p "${XDG_DATA_HOME:-$HOME/.local/share}/gwt"
   cp gwt.py "${XDG_DATA_HOME:-$HOME/.local/share}/gwt/gwt.py"
   cp -r gwtlib "${XDG_DATA_HOME:-$HOME/.local/share}/gwt/gwtlib"
   ```

3. Install wrappers:
   ```bash
   mkdir -p ~/.local/bin
   cp gwt.sh ~/.local/bin/
   [ -f gwt.fish ] && cp gwt.fish ~/.local/bin/
   ```

4. Add to your shell config (bash/zsh):
   ```bash
   # GWT setup
   source ~/.local/bin/gwt.sh
   export GWT_GIT_DIR=/path/to/your/repo.git  # Optional default
   ```

   For fish:
   ```fish
   # GWT setup
   source ~/.local/bin/gwt.fish
   set -gx GWT_GIT_DIR /path/to/your/repo.git  # Optional default
   ```

5. Reload your shell:
   ```bash
   source ~/.bashrc  # or source ~/.zshrc, or source ~/.config/fish/config.fish
   ```

**Uninstall:**
- Remove the AppDir used at install time (`$GWT_APPDIR` if set, otherwise
  `${XDG_DATA_HOME:-$HOME/.local/share}/gwt`)
- Remove wrappers: `rm -f ~/.local/bin/gwt.{sh,fish}`
- Remove any sourcing lines and `GWT_GIT_DIR` setting that you added to your shell config

## Configuration

### Git Directory

There are three ways to specify which git repository to work with:

1. Set the `GWT_GIT_DIR` environment variable directly:
   ```bash
   export GWT_GIT_DIR=/path/to/your/repo.git
   ```

2. Use the built-in command (this also saves it as the default in your config file):
   ```bash
   gwt --repo /path/to/your/repo.git
   ```

3. Configure a default repository in the config file (see below)

### Configuration File

GWT can be configured using a TOML file at `~/.config/gwt/config.toml`.

Example configuration:

```toml
# Default repository to use if GWT_GIT_DIR env var isn't set
default_repo = "/path/to/default/repo.git"

# User-wide GC defaults (built-in defaults are 7, 28, and 28 days)
[gc]
clean_days = 10
delete_days = 35
merged_days = 1

# Repository-specific configurations
[repos."/path/to/repo1.git"]
# Optional starting point for new branches and baseline for tree/gc
base_ref = "origin/main"
# Commands to run after creating a new worktree
# These run in the new worktree directory
post_create_commands = [
    "npm install",
    "cp ../.env.example .env",
    "echo 'Worktree setup complete!'"
]

[repos."/path/to/repo2.git"]
post_create_commands = [
    "pip install -e .",
    "pre-commit install"
]

# Override GC settings for one repository; omitted values inherit [gc]
[repos."/path/to/repo2.git".gc]
delete_days = 14
merged_days = 0
```

#### Configuration Options

- `default_repo`: Path to the git directory to use by default when `GWT_GIT_DIR` is not set
- `gc.clean_days` and `gc.delete_days`: User-wide GC age thresholds in integer days, with built-in defaults of 7 and 28. Zero is allowed. Ages measure the most recent file modification, including build output.
- `gc.merged_days`: User-wide deletion age for branches merged into the repository base ref, defaulting to 28 days and capped by `gc.delete_days`. Set it to 1 for earlier removal, as in the example above. Zero allows immediate removal when the other deletion checks pass.
- `repos.<git-dir>.gc.clean_days`, `repos.<git-dir>.gc.delete_days`, and `repos.<git-dir>.gc.merged_days`: Optional repository overrides. Each setting resolves independently: explicit CLI option, repository override, user-wide value, then built-in default.
- `repos.<git-dir>.post_create_commands`: List of shell commands to run after creating a new worktree. These commands run in the newly created worktree directory. Post-create commands run whenever `gwt switch` creates a worktree (for local branches, remote branches, or new branches with `-c`).
- `repos.<git-dir>.base_ref`: Base for new branches, `tree`, and merged-branch checks in `gc`. With `origin`, defaults to its recorded default branch (`origin/HEAD`); without `origin`, uses the main worktree's branch. New branch creation and `gc` fetch and refresh the remote default, while `tree` and `--no-fetch` use the cached ref. Set this option to choose a specific base.

The configuration file is created automatically when you first use the `gwt --repo` command. You can then edit it manually to add post-create commands or other settings.


## Usage

Show the stacked-PR tree (the default when run with no arguments):
```
gwt
gwt tree
```

List all worktrees as a flat table:
```
gwt list
gwt ls
```

Switch to a branch (creates worktree if needed):
```
gwt switch branch-name
gwt s branch-name
```

Create a new branch and worktree:
```
gwt switch -c branch-name
gwt s -c branch-name
gwt switch -c stacked-child --from parent-branch
```

Force create/reset a branch:
```
gwt switch -C branch-name
```

Switch to a remote branch (auto-tracks by default):
```
gwt switch remote-branch-name
# Or explicitly disable remote detection:
gwt switch --no-guess branch-name
```

Set the git directory for future commands:
```
gwt --repo /path/to/another/repo.git
```

Remove a worktree and clean up branches:

```bash
gwt remove branch-name
gwt rm branch-name
```

The removal behavior is context-aware:
- If the PR has been merged, `gwt rm` automatically cleans up the worktree, local branch, and remote branch
- If the branch was never pushed to a remote, it removes the worktree and prompts about the local branch
- If the branch is pushed but the PR isn't merged, it warns you and prompts for confirmation before each deletion

Bulk cleanup of merged-PR worktrees (local only, remote branches untouched):
```
gwt rm --merged
gwt rm --merged --plan  # preview only
gwt rm --merged -y      # skip the confirmation prompt
```

Fuzzy-find a worktree and switch to it:
```
gwt fz alph
gwt f alph
gwt fz        # no query: pick from all worktrees
```

The query is fuzzy-matched (via [rapidfuzz](https://github.com/rapidfuzz/RapidFuzz))
against each worktree's **full** branch name and **full** path — so `gwt fz forty`
finds `a-very-long-branch-name-that-exceeds-forty-characters`, and
`gwt fz repo.gwt/alpha` matches on the path. Unlike the `ls` table, the picker
never abbreviates the branch name to fit a column.

```
❯ feat
❯ feature-alpha    …/repo.gwt/feature-alpha
  feature-beta     …/repo.gwt/feature-beta
2/4 · enter: switch (cd to worktree) · shift+tab: change action · ↑/↓ move · esc: cancel
```

Keys:

| Key | Action |
| --- | --- |
| ↑ / ↓, `ctrl+p` / `ctrl+n` | move the selection |
| any character, `backspace`, `ctrl+u` | refine the query live |
| `enter` | run the current action on the selection |
| `shift+tab` | cycle the action Enter performs |
| `esc`, `ctrl+c` | cancel (your shell stays where it is) |

Shift+Tab cycles the action through `switch → path → tree → remove`, wrapping
around; the footer always shows what Enter will do:

- **`switch`** (default) — cd to the worktree, exactly like `gwt switch`
- **`path`** — print the worktree's absolute path
- **`tree`** — show the stacked-PR tree rooted at that branch (`gwt tree --base`)
- **`remove`** — remove the worktree and clean up branches (`gwt remove`)

Pass `--action` to start on a different action (it still cycles from there):
```
gwt fz --action path alph
```

A query that matches exactly one worktree skips the picker and acts immediately.
When there's no terminal to draw on (piped output, CI), `gwt fz` acts on the
best match instead of prompting, so it stays usable in scripts.

Show worktrees with commits as a stacked-PR tree:
```
gwt tree
```

The trunk (the repository base ref) is the root, and each worktree that has
commits ahead of the trunk is nested under the branch it is stacked on. The tree
structure itself shows what's stacked on what, so each node shows just two things:

- **`+N`** — the size of this branch's PR: commits it adds on top of its parent.
- **a sync badge** — `✓` in sync with its parent and the trunk; `↓N ⚠` behind the
  trunk by N (needs a rebase); `↻N` behind its parent by N (needs a restack);
  `(unrelated)` if it shares no history with the trunk.

…followed by the time since its last commit. The current worktree is marked `•`.

```
  origin/main (root)       7mo
• ├ feature-a    +3  ✓     2d
  │ └ feature-b  +1  ↻1 ⚠  1d   (needs restack onto feature-a)
  └ feature-c    +1  ↓3 ⚠  8d   (needs rebase onto main)
  +N this PR (vs parent) · ✓ synced · ↓N behind main · ↻N restack on parent
```

Pass `-l`/`--long` to also show the short SHA and worktree path. Pass `--pr` to
look up each branch's GitHub PR status (`OPEN`/`MERGED`/`CLOSED`) via the `gh` CLI —
this makes one network request per shown branch (run in parallel), so it's opt-in.

By default, stale branches (no commit in the last 30 days) are hidden so the tree
stays focused on active work; a `… N stale branch(es) hidden` footer tells you how
many were dropped. Ancestors of an active branch are always kept so the structure
stays intact.

Options:
- `-l`, `--long`: show the worktree path and SHA columns
- `--pr`: show each branch's GitHub PR status (`OPEN`/`MERGED`/`CLOSED`; needs `gh`)
- `--stale-days N`: hide branches with no commit in N days (default: 30)
- `-a`, `--all`: include stale branches (no age filtering)
- `--base BRANCH`: use a different branch as the tree root
- `--color {auto,always,never}`: control colorized output
- `--absolute`: show absolute worktree paths (implies `-l`)

## How it works

The installation combines a Python script (`gwt.py`) that handles the git
operations with shell functions (`gwt.sh` and `gwt.fish`) that handle directory
changing and tab completion. You choose where to source the shell integration.
