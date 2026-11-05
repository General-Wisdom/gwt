# gwtlib/cli.py
import argparse
import os
import sys

from gwtlib.config import HAS_TOML, get_config_path, load_config, save_config
from gwtlib.display import list_all_branches, list_worktrees
from gwtlib.fuzzy import ACTIONS, DEFAULT_ACTION, fuzzy_pick
from gwtlib.gc import gc_worktrees
from gwtlib.resolution import get_git_dir, get_git_dir_with_source
from gwtlib.tree import show_tree
from gwtlib.worktrees import remove_merged_worktrees, remove_worktree, switch_branch


def main():
    """Parse CLI arguments and dispatch to the matching subcommand."""
    parser = argparse.ArgumentParser(description="Git worktree wrapper")
    # NOTE: When adding new subcommands, also update the completion lists in:
    #   - gwt.sh   (commands="...")
    #   - gwt.fish (set -l commands ...)
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # Create a 'repo' subcommand
    repo_parser = subparsers.add_parser("repo", help="Set or show the git directory")
    repo_parser.add_argument(
        "git_dir", nargs="?", help="Path to the git directory (omit to show current)"
    )

    # Create a 'switch' subcommand with 's' as alias
    switch_parser = subparsers.add_parser(
        "switch", aliases=["s"], help="Switch to or create branch worktree"
    )
    switch_parser.add_argument("branch_name", help="Name of the branch to switch to")
    switch_parser.add_argument(
        "-c",
        "--create",
        action="store_true",
        help="Create a new branch before switching",
    )
    switch_parser.add_argument(
        "-C",
        "--force-create",
        action="store_true",
        help="Create a new branch, resetting if it exists",
    )
    switch_parser.add_argument(
        "--from",
        dest="from_ref",
        metavar="REF",
        help="Start a new branch from this ref instead of the repository base",
    )
    switch_parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Use the cached remote ref when creating a branch",
    )
    switch_parser.add_argument(
        "--guess",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Guess remote branch names (default: enabled)",
    )

    # Create a 'remove' subcommand with 'rm' as alias
    remove_parser = subparsers.add_parser(
        "remove", aliases=["rm"], help="Remove a worktree and optionally its branch"
    )
    remove_parser.add_argument(
        "branch_name",
        nargs="?",
        help="Name of the branch worktree to remove (omit with --merged)",
    )
    remove_parser.add_argument(
        "--merged",
        action="store_true",
        help="Bulk-remove worktrees whose GitHub PRs are merged (requires gh)",
    )
    remove_parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip confirmation prompt (with --merged)",
    )
    remove_parser.add_argument(
        "-p",
        "--plan",
        action="store_true",
        help="Show plan only, don't execute (with --merged)",
    )

    # Create a 'list' subcommand that's implicit if no command is provided
    list_parser = subparsers.add_parser(
        "list", aliases=["ls", "l"], help="List all worktrees"
    )
    list_parser.add_argument(
        "--branches",
        choices=["all", "local", "worktrees"],
        nargs="?",
        const="all",
        help="List branch names for completion (default: all)",
    )
    list_parser.add_argument(
        "--git-dir", help="Explicitly specify the git directory (for tab completion)"
    )

    # New flags
    list_parser.add_argument(
        "--raw", action="store_true", help="Show raw `git worktree list` output"
    )
    list_parser.add_argument(
        "-v", "--verbose", action="store_true", help="Show detailed warnings (if any)"
    )
    list_parser.add_argument("--no-warn", action="store_true", help="Suppress warnings")
    list_parser.add_argument(
        "--status",
        action="store_true",
        help="Show '!' marker for dirty worktrees (slower)",
    )
    list_parser.add_argument(
        "--color",
        choices=["auto", "always", "never"],
        default="auto",
        help="Colorize output: auto (default), always, or never",
    )
    list_parser.add_argument(
        "--absolute",
        action="store_true",
        help="Show absolute paths instead of relative",
    )
    list_parser.add_argument(
        "--annotate",
        choices=["none", "bash", "fish"],
        default="none",
        help="Annotate branch completion output for shells",
    )

    # Create a 'tree' subcommand: stacked-PR tree of worktrees with commits
    tree_parser = subparsers.add_parser(
        "tree", help="Show worktrees with commits as a stacked-PR tree"
    )
    tree_parser.add_argument(
        "--base",
        help="Ref to use as the tree root (default: repository base ref)",
    )
    tree_parser.add_argument(
        "--color",
        choices=["auto", "always", "never"],
        default="auto",
        help="Colorize output: auto (default), always, or never",
    )
    tree_parser.add_argument(
        "-l",
        "--long",
        dest="long",
        action="store_true",
        help="Show the worktree path (and full SHA column)",
    )
    tree_parser.add_argument(
        "--absolute",
        action="store_true",
        help="Show absolute paths instead of relative (implies -l)",
    )
    tree_parser.add_argument(
        "--stale-days",
        type=int,
        default=30,
        help="Hide branches with no commit in this many days (default: 30)",
    )
    tree_parser.add_argument(
        "-a",
        "--all",
        dest="show_all",
        action="store_true",
        help="Include stale branches (don't filter by age)",
    )
    tree_parser.add_argument(
        "--pr",
        dest="show_pr",
        action="store_true",
        help="Look up each branch's GitHub PR status (needs gh; slower)",
    )

    # Create a 'fz' subcommand: fuzzy-match worktrees and pick one interactively
    fz_parser = subparsers.add_parser(
        "fz", aliases=["f"], help="Fuzzy-find a worktree and switch to it"
    )
    fz_parser.add_argument(
        "query", nargs="?", default="", help="Fuzzy query (omit to list all worktrees)"
    )
    fz_parser.add_argument(
        "--action",
        choices=ACTIONS,
        default=DEFAULT_ACTION,
        help=f"Action Enter performs (default: {DEFAULT_ACTION}); shift+tab cycles it",
    )
    fz_parser.add_argument(
        "--color",
        choices=["auto", "always", "never"],
        default="auto",
        help="Colorize output: auto (default), always, or never",
    )

    # Special command to get the default repository from config
    _get_repo_parser = subparsers.add_parser(
        "get-repo", help="Get the default repository from config (internal use)"
    )

    # Create a 'gc' subcommand for garbage collection
    gc_parser = subparsers.add_parser(
        "gc", help="Clean up stale worktrees (garbage collect)"
    )
    gc_parser.add_argument(
        "--clean-days",
        type=int,
        default=None,
        help="Days before cleaning (default: configured value or 7)",
    )
    gc_parser.add_argument(
        "--delete-days",
        type=int,
        default=None,
        help="Days before deletion (default: configured value or 28)",
    )
    gc_parser.add_argument(
        "--merged-days",
        type=int,
        default=None,
        help="Days before deleting merged branches (default: configured value or 28, capped by --delete-days)",
    )
    gc_parser.add_argument(
        "--clean-cmd",
        type=str,
        default=None,
        help="Command to run for cleaning (default: auto-detect or 'just clean')",
    )
    gc_parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip confirmation prompt",
    )
    gc_parser.add_argument(
        "-p",
        "--plan",
        action="store_true",
        help="Show plan only, don't execute",
    )

    args = parser.parse_args()
    if args.command in ("switch", "s") and (args.from_ref or args.no_fetch):
        if not (args.create or args.force_create):
            parser.error("--from and --no-fetch require -c or -C")

    # Handle special commands that don't need a configured git dir
    if args.command == "repo":
        if args.git_dir:
            # Auto-detect if we need to append .git for non-bare repos
            git_dir = args.git_dir
            if os.path.isdir(git_dir):
                dot_git = os.path.join(git_dir, ".git")
                if os.path.isdir(dot_git):
                    git_dir = dot_git

            # Set the git directory
            print(f"GWT_GIT_DIR={git_dir}")

            # Update the config if TOML is available
            if HAS_TOML:
                config = load_config()
                config["default_repo"] = git_dir
                save_config(config)
                print(f"Default repo set to {git_dir}", file=sys.stderr)
            else:
                print(
                    "Note: Config file not updated (TOML support not available)",
                    file=sys.stderr,
                )
        else:
            # Show the current git directory
            current_git_dir = get_git_dir()
            if current_git_dir:
                print(f"Current repo: {current_git_dir}")
            else:
                print("No repo currently configured")
        return
    elif args.command == "get-repo":
        # Special command to output the default repo from config
        # This is used by the shell completion function
        if HAS_TOML:
            config = load_config()
            if config.get("default_repo") and os.path.isdir(config["default_repo"]):
                print(config["default_repo"])
        return

    # If no command specified, default to the stacked-PR tree view
    if args.command is None:
        args.command = "tree"

    # Resolve git dir with new function; explicit arg for list only
    if (
        hasattr(args, "git_dir")
        and args.command in ["list", "ls", "l"]
        and args.git_dir
    ):
        explicit_arg = args.git_dir
    else:
        explicit_arg = None

    git_dir, source, meta = get_git_dir_with_source(explicit_git_dir=explicit_arg)

    if not git_dir:
        # Error message templates:
        # E001: no repo detected and no valid fallbacks
        # E002: env invalid
        # E003: config invalid

        if source == "env_invalid":
            print(
                f"Error [E002]: GWT_GIT_DIR points to an invalid git directory: {meta.get('env')}",
                file=sys.stderr,
            )
            print(
                "hint: Ensure it points to a valid bare repo or to /path/to/repo/.git",
                file=sys.stderr,
            )
            print(
                "hint: Set with: export GWT_GIT_DIR=/path/to/repo/.git or run: gwt repo /path/to/repo.git",
                file=sys.stderr,
            )
            sys.exit(1)
        if source == "config_invalid":
            cfg_path = get_config_path()
            print(
                f"Error [E003]: default_repo in config is invalid: {meta.get('config')}",
                file=sys.stderr,
            )
            print(
                "hint: Update it by running: gwt repo /path/to/repo.git",
                file=sys.stderr,
            )
            print(f"hint: Or edit config: {cfg_path}", file=sys.stderr)
            sys.exit(1)

        # No detection, no env/config
        print(
            "Error [E001]: No git repository detected here and no valid GWT_GIT_DIR or default_repo configured.",
            file=sys.stderr,
        )
        print("hint: cd into any git repo; or", file=sys.stderr)
        print("hint: set GWT_GIT_DIR=/path/to/repo/.git; or", file=sys.stderr)
        print("hint: run: gwt repo /path/to/repo.git", file=sys.stderr)
        sys.exit(1)
    # Narrow type for static checkers
    assert git_dir is not None

    # Now pass git_dir to all functions that need it
    if args.command == "repo":
        # Just print a message for the shell script to handle
        print(f"GWT_GIT_DIR={args.git_dir}")
    elif args.command in ["switch", "s"]:
        switch_branch(
            args.branch_name,
            git_dir,
            create=getattr(args, "create", False),
            force_create=getattr(args, "force_create", False),
            guess=getattr(args, "guess", True),
            from_ref=getattr(args, "from_ref", None),
            fetch=not getattr(args, "no_fetch", False),
        )
    elif args.command in ["remove", "rm"]:
        if args.merged and args.branch_name:
            parser.error("cannot combine a branch name with --merged")
        if not args.merged and not args.branch_name:
            parser.error("a branch name or --merged is required")
        if not args.merged and (args.plan or args.yes):
            parser.error("--plan and --yes require --merged")
        if args.merged:
            sys.exit(
                remove_merged_worktrees(git_dir, yes=args.yes, plan_only=args.plan)
            )
        else:
            remove_worktree(args.branch_name, git_dir)
    elif args.command in ["fz", "f"]:
        sys.exit(
            fuzzy_pick(
                git_dir,
                query=getattr(args, "query", ""),
                action=getattr(args, "action", DEFAULT_ACTION),
                color=getattr(args, "color", "auto"),
            )
        )
    elif args.command == "tree":
        absolute = getattr(args, "absolute", False)
        show_tree(
            git_dir,
            base=getattr(args, "base", None),
            color=getattr(args, "color", "auto"),
            absolute=absolute,
            stale_days=getattr(args, "stale_days", 30),
            show_all=getattr(args, "show_all", False),
            show_path=getattr(args, "long", False) or absolute,
            show_pr=getattr(args, "show_pr", False),
        )
    elif args.command in ["list", "ls", "l"]:
        if hasattr(args, "branches") and args.branches:
            # Pass annotate flag down
            annotate = getattr(args, "annotate", "none")
            list_all_branches(
                git_dir,
                mode=args.branches,
                annotate=annotate if annotate != "none" else None,
            )
        else:
            list_worktrees(
                git_dir,
                branches_only=False,
                raw=getattr(args, "raw", False),
                verbose=getattr(args, "verbose", False),
                no_warn=getattr(args, "no_warn", False),
                show_status=getattr(args, "status", False),
                color=getattr(args, "color", "auto"),
                absolute=getattr(args, "absolute", False),
            )
    elif args.command == "gc":
        gc_worktrees(
            git_dir,
            clean_days=args.clean_days,
            delete_days=args.delete_days,
            merged_days=args.merged_days,
            clean_cmd=getattr(args, "clean_cmd", None),
            yes=getattr(args, "yes", False),
            plan_only=getattr(args, "plan", False),
        )
