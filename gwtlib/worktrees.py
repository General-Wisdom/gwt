# gwtlib/worktrees.py
#
# TODO: Refactor _remove_all, _remove_local_only, _remove_with_prompts to reduce duplication.
# Extract common operations into helpers:
#   - _do_preflight_checks() - dirty/locked checks with prompts
#   - _do_remove_worktree() - worktree removal + error handling
#   - _do_delete_local_branch() - branch deletion + error handling
#   - _do_delete_remote_branch() - remote deletion + error handling (partially exists)

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from gwtlib.base import BaseRefError, prepare_base_ref
from gwtlib.branches import (
    branch_exists_locally,
    can_delete_remote_branch,
    delete_remote_branch,
    find_remote_branch,
    get_remote_tracking_branch,
    remote_branch_exists,
)
from gwtlib.config import get_repo_config
from gwtlib.git_ops import (
    _parallel_map,
    is_worktree_dirty,
    run_git_command,
    run_git_quiet,
    run_git_rc,
)
from gwtlib.github import get_pr_info, get_pr_state
from gwtlib.parsing import get_main_branch_name, get_worktree_list
from gwtlib.paths import get_main_worktree_path, get_worktree_base
from gwtlib.ui import prompt_yes_no


def create_worktree_for_branch(branch_name, git_dir, worktree_path):
    """Create a worktree for an existing local branch.

    This creates the git worktree and then runs any post-create commands
    configured for this repository (e.g., npm install, pip install).
    """
    try:
        run_git_command(["worktree", "add", worktree_path, branch_name], git_dir)
        print(f"Created worktree at {worktree_path}", file=sys.stderr)
        run_post_create_commands(git_dir, worktree_path, branch_name)
        print(f"cd {worktree_path}")
    except subprocess.CalledProcessError as e:
        handle_worktree_error(e, branch_name)
        sys.exit(1)


def create_tracking_worktree(branch_name, git_dir, remote_ref, worktree_path):
    """Create a worktree that tracks a remote branch.

    This creates a local branch tracking the remote, creates the git worktree,
    and then runs any post-create commands configured for this repository.
    """
    try:
        # Create local branch tracking the remote
        run_git_command(
            ["worktree", "add", "-b", branch_name, worktree_path, remote_ref], git_dir
        )
        print(f"Branch '{branch_name}' set up to track '{remote_ref}'", file=sys.stderr)
        print(f"Created worktree at {worktree_path}", file=sys.stderr)
        run_post_create_commands(git_dir, worktree_path, branch_name)
        print(f"cd {worktree_path}")
    except subprocess.CalledProcessError as e:
        handle_worktree_error(e, branch_name)
        sys.exit(1)


def create_new_worktree(
    branch_name, git_dir, worktree_path, base_ref=None, force=False, fetch=True
):
    """Create or reset a branch from the selected base, then check it out."""
    try:
        start_point = prepare_base_ref(git_dir, ref=base_ref, fetch=fetch)
        option = "-B" if force else "-b"
        run_git_command(
            [
                "worktree",
                "add",
                "--no-track",
                option,
                branch_name,
                worktree_path,
                start_point,
            ],
            git_dir,
        )
        print(
            f"Created worktree at {worktree_path} from {start_point}", file=sys.stderr
        )
        run_post_create_commands(git_dir, worktree_path, branch_name)
        print(f"cd {worktree_path}")
    except BaseRefError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        handle_worktree_error(e, branch_name)
        sys.exit(1)


def handle_worktree_error(e, branch_name):
    """Handle errors from worktree creation."""
    # Show git's actual error message if available
    if hasattr(e, 'stderr') and e.stderr:
        print(f"Error: {e.stderr.strip()}", file=sys.stderr)
    elif hasattr(e, 'stdout') and e.stdout:
        print(f"Error: {e.stdout.strip()}", file=sys.stderr)
    else:
        print(
            f"Error creating worktree for branch '{branch_name}': {e}", file=sys.stderr
        )


def run_post_create_commands(git_dir, worktree_path, branch_name):
    """Run post-create commands for a worktree."""
    repo_config = get_repo_config(git_dir)
    if repo_config.get("post_create_commands"):
        print(f"Running post-create commands for {branch_name}...", file=sys.stderr)
        current_dir = os.getcwd()
        try:
            os.chdir(worktree_path)
            for cmd in repo_config["post_create_commands"]:
                print(f"Running: {cmd}", file=sys.stderr)
                # Redirect stdout to stderr to not interfere with cd command
                result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
                if result.stdout:
                    print(result.stdout, file=sys.stderr)
                if result.stderr:
                    print(result.stderr, file=sys.stderr)
                if result.returncode != 0:
                    raise subprocess.CalledProcessError(result.returncode, cmd)
        except Exception as e:
            print(f"Error running post-create commands: {e}", file=sys.stderr)
        finally:
            os.chdir(current_dir)


def switch_branch(
    branch_name,
    git_dir,
    create=False,
    force_create=False,
    guess=True,
    from_ref=None,
    fetch=True,
):
    """Unified switch logic that handles all branch scenarios."""
    worktree_base = get_worktree_base(git_dir)
    worktree_path = os.path.join(worktree_base, branch_name)

    # Special handling for switching to main repo
    if not (create or force_create) and branch_name == get_main_branch_name(git_dir):
        main_path = get_main_worktree_path(git_dir)
        if main_path:
            print(f"cd {main_path}")
            return

    # Check if worktree already exists
    worktrees = get_worktree_list(git_dir, include_main=True)
    for wt in worktrees:
        if wt["branch"] == branch_name:
            if create:
                print(f"Error: Branch '{branch_name}' already exists", file=sys.stderr)
                print("Use -C to force create", file=sys.stderr)
                sys.exit(1)
            if force_create:
                print(
                    f"Error: Branch '{branch_name}' is checked out in a worktree; "
                    "cannot reset it with -C.",
                    file=sys.stderr,
                )
                sys.exit(1)
            print(f"cd {wt['path']}")
            return

    # Handle create flags
    if force_create:
        create_new_worktree(
            branch_name,
            git_dir,
            worktree_path,
            base_ref=from_ref,
            force=True,
            fetch=fetch,
        )
        return

    if create:
        create_new_worktree(
            branch_name,
            git_dir,
            worktree_path,
            base_ref=from_ref,
            fetch=fetch,
        )
        return

    # Check if local branch exists - create worktree for it
    # (this also runs any configured post-create commands)
    if branch_exists_locally(branch_name, git_dir):
        print(
            f"Branch '{branch_name}' exists locally but has no worktree. Creating worktree...",
            file=sys.stderr,
        )
        create_worktree_for_branch(branch_name, git_dir, worktree_path)
        return

    # Check remote branches if guess is enabled
    if guess:
        remote_ref = find_remote_branch(branch_name, git_dir)
        if remote_ref:
            create_tracking_worktree(branch_name, git_dir, remote_ref, worktree_path)
            return

    # Branch doesn't exist
    print(f"fatal: invalid reference: {branch_name}", file=sys.stderr)
    if guess:
        print(
            f"hint: If you meant to create a new branch, use: gwt switch -c {branch_name}",
            file=sys.stderr,
        )
    else:
        print(
            f"hint: If you meant to check out a remote branch, use: gwt switch --guess {branch_name}",
            file=sys.stderr,
        )
        print(
            f"hint: If you meant to create a new branch, use: gwt switch -c {branch_name}",
            file=sys.stderr,
        )
    sys.exit(1)


def _get_safe_dir_if_needed(worktree_path: str, git_dir: str) -> Optional[str]:
    """Check if we're in the worktree being removed, return safe dir if so.

    Returns:
        The safe directory to change to, or None if not needed.
    """
    current_dir = os.getcwd()
    worktree_abs = os.path.abspath(worktree_path)
    current_abs = os.path.abspath(current_dir)

    if current_abs.startswith(worktree_abs + os.sep) or current_abs == worktree_abs:
        git_dir_path = Path(git_dir).resolve()

        if git_dir_path.name == ".git" and git_dir_path.is_dir():
            # Non-bare repo: git_dir is /path/to/repo/.git
            safe_dir = str(git_dir_path.parent)
        else:
            # Bare repo: git_dir is /path/to/repo.git
            safe_dir = os.path.dirname(get_worktree_base(git_dir))

        return safe_dir
    return None


def _is_worktree_locked(worktree_path: str, git_dir: str) -> bool:
    """Check if worktree is locked.

    Returns True (locked) if we cannot determine the state, to prevent accidental deletion.
    """
    try:
        from gwtlib.parsing import parse_worktree_porcelain

        entries = parse_worktree_porcelain(git_dir, include_main=False)
        if entries:
            for entry in entries:
                if entry.get("path") == worktree_path:
                    return entry.get("locked", False)
    except Exception as e:
        print(
            f"Warning: failed to check lock state for {worktree_path}: {e}",
            file=sys.stderr,
        )
        return True  # Fail closed: assume locked if we can't check
    return False


class PreflightError(Exception):
    """Raised when pre-flight checks fail."""


def _preflight_check_removal(
    branch_name: str,
    git_dir: str,
    worktree_path: str,
    remote_name: Optional[str],
    check_remote: bool = True,
) -> list:
    """Run pre-flight checks before removal.

    Checks:
    - Worktree is not locked (hard failure)
    - Remote branch can be deleted (dry-run) if applicable (hard failure)

    Returns list of warnings (e.g., dirty worktree, missing local branch).
    Raises PreflightError for hard failures that should block removal.
    """
    errors = []
    warnings = []

    # Check worktree state - dirty is a warning, locked is an error
    if is_worktree_dirty(worktree_path):
        warnings.append(f"Worktree has uncommitted changes: {worktree_path}")

    if _is_worktree_locked(worktree_path, git_dir):
        errors.append(f"Worktree is locked: {worktree_path}")

    # Missing local branch is OK - just skip that step
    if not branch_exists_locally(branch_name, git_dir):
        warnings.append(f"Local branch '{branch_name}' does not exist (will skip)")

    # Check remote deletion is possible (dry-run)
    if check_remote and remote_name:
        can_delete, error_msg = can_delete_remote_branch(
            branch_name, remote_name, git_dir
        )
        if not can_delete:
            errors.append(
                f"Cannot delete remote branch '{remote_name}/{branch_name}': {error_msg}"
            )

    if errors:
        raise PreflightError("\n".join(errors))

    return warnings


def remove_worktree(branch_name: str, git_dir: str) -> None:
    """Remove a worktree and optionally its local and remote branches.

    The behavior depends on the branch state:

    1. PR is merged: Automatically removes worktree, local branch, and remote branch.
    2. Branch not synced to remote: Removes worktree, prompts for local branch deletion.
    3. Branch synced but PR not merged: Shows warning, prompts for each deletion.
    """
    try:
        # Find the worktree path using our shared function
        worktrees = get_worktree_list(git_dir)

        # Find the worktree for this branch
        worktree_path: Optional[str] = None
        for worktree in worktrees:
            if worktree["branch"] == branch_name:
                worktree_path = worktree["path"]
                break

        if not worktree_path:
            print(
                f"Error: Worktree for branch '{branch_name}' not found", file=sys.stderr
            )
            sys.exit(1)
        assert worktree_path is not None

        # Check if we need to change directory after removal
        safe_dir = _get_safe_dir_if_needed(worktree_path, git_dir)

        # Determine branch state
        remote_ref = get_remote_tracking_branch(branch_name, git_dir)
        # Fallback for branches pushed without upstream tracking
        if remote_ref is None:
            remote_ref = find_remote_branch(branch_name, git_dir)
        has_remote = remote_ref is not None and remote_branch_exists(
            remote_ref, git_dir
        )

        # Parse remote info for deletion
        remote_name: Optional[str] = None
        if has_remote and remote_ref:
            # remote_ref is like 'origin/branch-name'
            parts = remote_ref.split("/", 1)
            if len(parts) == 2:
                remote_name = parts[0]

        # Check PR state if branch has a remote
        pr_state = None
        pr_is_merged = False
        if has_remote:
            pr_info = get_pr_state(branch_name, cwd=worktree_path)
            if pr_info:
                pr_state, pr_is_merged = pr_info

        # Determine removal strategy based on state
        if pr_is_merged:
            # Case 1: PR is merged - clean up everything automatically
            print(
                f"PR for '{branch_name}' has been merged. Cleaning up...",
                file=sys.stderr,
            )
            _remove_all(
                branch_name,
                git_dir,
                worktree_path,
                safe_dir,
                remote_name,
            )
        elif not has_remote:
            # Case 2: Branch not synced to remote - current behavior
            _remove_local_only(branch_name, git_dir, worktree_path, safe_dir)
        else:
            # Case 3: Branch synced to remote but PR not merged (or no PR)
            if pr_state == "OPEN":
                print(
                    f"\nWARNING: PR for '{branch_name}' is still OPEN!",
                    file=sys.stderr,
                )
            elif pr_state == "CLOSED":
                print(
                    f"\nWARNING: PR for '{branch_name}' was CLOSED (not merged).",
                    file=sys.stderr,
                )
            else:
                print(
                    f"\nWARNING: Branch '{branch_name}' is synced to remote.",
                    file=sys.stderr,
                )
            print(
                "Others may have access to this branch. Proceeding with caution.\n",
                file=sys.stderr,
            )
            _remove_with_prompts(
                branch_name,
                git_dir,
                worktree_path,
                safe_dir,
                remote_name,
            )

    except subprocess.CalledProcessError as e:
        print(f"Error removing worktree: {e}", file=sys.stderr)
        sys.exit(1)


def _remove_all(
    branch_name: str,
    git_dir: str,
    worktree_path: str,
    safe_dir: Optional[str],
    remote_name: Optional[str],
) -> None:
    """Remove worktree, local branch, and remote branch without prompting.

    Operations are ordered for best-effort atomicity:
    1. Pre-flight checks (verify everything can be deleted)
    2. Delete remote branch (most likely to fail, network operation)
    3. Delete local branch
    4. Remove worktree (least important, local cleanup)

    This ordering means if any step fails, subsequent steps haven't happened yet,
    and the user can fix the issue and retry.
    """
    # Pre-flight checks - verify everything before deleting anything
    try:
        warnings = _preflight_check_removal(
            branch_name, git_dir, worktree_path, remote_name, check_remote=True
        )
    except PreflightError as e:
        print(f"Cannot proceed:\n{e}", file=sys.stderr)
        print(
            "\nNo changes were made. Fix the issues above and retry.", file=sys.stderr
        )
        sys.exit(1)

    # Show warnings and confirm if needed
    if warnings:
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        if not prompt_yes_no("Continue anyway?"):
            print("Aborted. No changes were made.", file=sys.stderr)
            sys.exit(0)

    if safe_dir:
        print(
            f"You're in the worktree being removed. Will change to {safe_dir} after removal.",
            file=sys.stderr,
        )

    # Track what we've done for error reporting
    deleted_remote = False
    deleted_local = False
    removed_worktree = False

    try:
        # Step 1: Delete remote branch first (network operation, most likely to fail)
        if remote_name:
            success, error_msg = delete_remote_branch(branch_name, remote_name, git_dir)
            if success:
                print(
                    f"Deleted remote branch '{remote_name}/{branch_name}'",
                    file=sys.stderr,
                )
                deleted_remote = True
            else:
                # Check if it's already deleted (not a real error)
                if "remote ref does not exist" in error_msg.lower():
                    print(
                        f"Remote branch '{remote_name}/{branch_name}' already deleted",
                        file=sys.stderr,
                    )
                    deleted_remote = True
                else:
                    raise RuntimeError(
                        f"Failed to delete remote branch: {error_msg}"
                    ) from None

        # Step 2: Remove worktree (must happen before branch deletion)
        # Git refuses to delete a branch that's checked out in a worktree
        if safe_dir:
            os.chdir(safe_dir)

        run_git_command(["worktree", "remove", worktree_path], git_dir, capture=False)
        print(f"Removed worktree for '{branch_name}'", file=sys.stderr)
        removed_worktree = True

        # Step 3: Delete local branch (now safe since worktree is removed)
        if branch_exists_locally(branch_name, git_dir):
            try:
                run_git_command(["branch", "-D", branch_name], git_dir, capture=False)
                print(f"Deleted local branch '{branch_name}'", file=sys.stderr)
                deleted_local = True
            except subprocess.CalledProcessError as e:
                error_msg = e.stderr.strip() if e.stderr else str(e)
                raise RuntimeError(f"Failed to delete local branch: {error_msg}") from e
        else:
            print(f"Local branch '{branch_name}' already deleted", file=sys.stderr)
            deleted_local = True

    except RuntimeError as e:
        # Report what succeeded and what failed
        print(f"\nError during removal: {e}", file=sys.stderr)
        print("\nStatus:", file=sys.stderr)
        if remote_name:
            status = "deleted" if deleted_remote else "NOT deleted"
            print(f"  Remote branch: {status}", file=sys.stderr)
        print(
            f"  Local branch: {'deleted' if deleted_local else 'NOT deleted'}",
            file=sys.stderr,
        )
        print(
            f"  Worktree: {'removed' if removed_worktree else 'NOT removed'}",
            file=sys.stderr,
        )
        sys.exit(1)

    # Output cd command if needed
    if safe_dir:
        print(f"cd {safe_dir}")


def _remove_local_only(
    branch_name: str,
    git_dir: str,
    worktree_path: str,
    safe_dir: Optional[str],
) -> None:
    """Remove worktree and prompt for local branch deletion (original behavior).

    Order: worktree -> local branch (git refuses to delete a branch checked out in a worktree).
    """
    # Check for dirty worktree upfront
    if is_worktree_dirty(worktree_path):
        print(
            f"WARNING: Worktree has uncommitted changes: {worktree_path}",
            file=sys.stderr,
        )
        if not prompt_yes_no("Continue anyway?"):
            print("Aborted.", file=sys.stderr)
            return

    if safe_dir:
        print(
            f"Note: You're in this worktree. Will change to {safe_dir} after removal.",
            file=sys.stderr,
        )

    # Ask about branch deletion upfront (before removing worktree)
    delete_local = prompt_yes_no(f"Delete local branch '{branch_name}'?")

    # Step 1: Remove worktree first (required before branch can be deleted)
    if safe_dir:
        os.chdir(safe_dir)
    try:
        run_git_command(["worktree", "remove", worktree_path], git_dir, capture=False)
        print(f"Removed worktree for '{branch_name}'", file=sys.stderr)
    except subprocess.CalledProcessError as e:
        error_msg = e.stderr.strip() if e.stderr else str(e)
        print(f"Failed to remove worktree: {error_msg}", file=sys.stderr)
        # Output cd command if needed even on failure
        if safe_dir:
            print(f"cd {safe_dir}")
        return

    # Step 2: Delete local branch (now safe since worktree is removed)
    if delete_local:
        try:
            run_git_command(["branch", "-D", branch_name], git_dir, capture=False)
            print(f"Deleted local branch '{branch_name}'", file=sys.stderr)
        except subprocess.CalledProcessError as e:
            error_msg = e.stderr.strip() if e.stderr else str(e)
            print(f"Failed to delete local branch: {error_msg}", file=sys.stderr)

    # Output cd command if needed
    if safe_dir:
        print(f"cd {safe_dir}")


def _remove_with_prompts(
    branch_name: str,
    git_dir: str,
    worktree_path: str,
    safe_dir: Optional[str],
    remote_name: Optional[str],
) -> None:
    """Remove with explicit prompts for each component.

    For cautious removal (when PR is not merged), we ask about each component.
    Order: remote -> worktree -> local (git refuses to delete a branch checked out in a worktree).
    """
    # Show what will be prompted
    print("The following may be removed:", file=sys.stderr)
    if remote_name:
        print(f"  - Remote branch: {remote_name}/{branch_name}", file=sys.stderr)
    print(f"  - Local branch: {branch_name}", file=sys.stderr)
    print(f"  - Worktree: {worktree_path}", file=sys.stderr)
    print("", file=sys.stderr)

    # Check for dirty worktree upfront
    if is_worktree_dirty(worktree_path):
        print(
            f"WARNING: Worktree has uncommitted changes: {worktree_path}",
            file=sys.stderr,
        )
        if not prompt_yes_no("Continue anyway?"):
            print("Aborted.", file=sys.stderr)
            return

    # Check for locked worktree
    if _is_worktree_locked(worktree_path, git_dir):
        print(f"WARNING: Worktree is locked: {worktree_path}", file=sys.stderr)
        if not prompt_yes_no("Continue anyway?"):
            print("Aborted.", file=sys.stderr)
            return

    if safe_dir:
        print(
            f"Note: You're in this worktree. Will change to {safe_dir} after removal.",
            file=sys.stderr,
        )

    # Gather user choices upfront (before making any changes)
    delete_remote = False
    if remote_name:
        delete_remote = prompt_yes_no(
            f"Delete remote branch '{remote_name}/{branch_name}'?"
        )
    delete_local = prompt_yes_no(f"Delete local branch '{branch_name}'?")
    remove_worktree = prompt_yes_no(f"Remove worktree for '{branch_name}'?")

    # Step 1: Remote branch
    if delete_remote and remote_name:
        # Pre-check before committing
        can_delete, error_msg = can_delete_remote_branch(
            branch_name, remote_name, git_dir
        )
        if not can_delete:
            print(f"Cannot delete remote branch: {error_msg}", file=sys.stderr)
            if not prompt_yes_no("Continue with local cleanup?"):
                print("Aborted.", file=sys.stderr)
                return
        else:
            success, error_msg = delete_remote_branch(branch_name, remote_name, git_dir)
            if success:
                print(
                    f"Deleted remote branch '{remote_name}/{branch_name}'",
                    file=sys.stderr,
                )
            else:
                print(f"Failed to delete remote branch: {error_msg}", file=sys.stderr)

    # Step 2: Worktree (must happen before local branch deletion)
    if remove_worktree:
        if safe_dir:
            os.chdir(safe_dir)
        try:
            run_git_command(
                ["worktree", "remove", worktree_path], git_dir, capture=False
            )
            print(f"Removed worktree for '{branch_name}'", file=sys.stderr)
        except subprocess.CalledProcessError as e:
            error_msg = e.stderr.strip() if e.stderr else str(e)
            print(f"Failed to remove worktree: {error_msg}", file=sys.stderr)
            # Can't delete branch if worktree removal failed
            if delete_local:
                print(
                    "Skipping local branch deletion (worktree still exists)",
                    file=sys.stderr,
                )
            if safe_dir:
                print(f"cd {safe_dir}")
            return

    # Step 3: Local branch (now safe since worktree is removed)
    if delete_local:
        if not remove_worktree:
            # User declined worktree removal, so we can't delete the branch
            print(
                "Skipping local branch deletion (worktree still exists)",
                file=sys.stderr,
            )
        else:
            try:
                run_git_command(["branch", "-D", branch_name], git_dir, capture=False)
                print(f"Deleted local branch '{branch_name}'", file=sys.stderr)
            except subprocess.CalledProcessError as e:
                error_msg = e.stderr.strip() if e.stderr else str(e)
                print(f"Failed to delete local branch: {error_msg}", file=sys.stderr)

    # Output cd command if needed
    if safe_dir:
        print(f"cd {safe_dir}")


# --- Bulk removal: worktrees whose GitHub PRs are merged ---


@dataclass
class MergedRmPlan:
    """Plan for bulk removal of worktrees whose PRs are merged."""

    to_remove: List[dict]  # Worktrees with a MERGED PR, clean and unlocked
    skipped_dirty: List[dict]  # MERGED PR but worktree is dirty
    skipped_locked: List[dict]  # MERGED PR but worktree is locked
    skipped_diverged: List[dict]  # MERGED PR but local commits not in the PR
    skipped_failed: List[Tuple[dict, str]]  # PR lookup/verify failed (worktree, reason)
    lookup_failed_count: int  # Worktrees whose PR lookup itself failed
    skipped_other: int  # Worktrees without a merged PR (kept silently)


def create_merged_rm_plan(git_dir: str) -> MergedRmPlan:
    """Find worktrees whose GitHub PRs are merged, split by removal safety.

    PR state is looked up in parallel (one `gh` call per worktree, network-bound).
    A worktree is only removable when its local branch tip is contained in the
    merged PR's head -- otherwise `git branch -D` would destroy local commits
    (a reused branch name, or commits made after the PR merged). The verified
    tip SHA is recorded on the entry so execution can re-check it later.
    """
    worktrees = get_worktree_list(git_dir, include_main=False)

    def fetch(wt):
        branch = wt.get("branch")
        if not branch:
            return wt, ("other", None)
        info = get_pr_info(branch, cwd=wt["path"], quiet=True)
        if info.error:
            return wt, ("lookup-failed", info.error)
        if not info.is_merged:
            return wt, ("other", None)
        # Local tip must be contained in the merged PR's head
        if not info.head_ref_oid:
            return wt, ("verify-failed", "PR head unknown")
        try:
            tip = run_git_quiet(
                ["rev-parse", f"refs/heads/{branch}"], git_dir
            ).stdout.strip()
        except subprocess.CalledProcessError:
            return wt, ("verify-failed", "could not resolve branch tip")
        rc = run_git_rc(
            ["merge-base", "--is-ancestor", f"refs/heads/{branch}", info.head_ref_oid],
            git_dir,
        )
        # Exit codes: 0 = ancestor, 1 = not an ancestor, 128 = error (e.g. the
        # PR head object is missing locally after a suggestion push or a commit
        # from another clone). An error must not masquerade as "diverged".
        if rc == 1:
            return wt, ("diverged", None)
        if rc != 0:
            return wt, ("verify-failed", "PR head not available locally (fetch first?)")
        wt["tip"] = tip
        return wt, ("merged", None)

    results = _parallel_map(fetch, worktrees)

    to_remove = []
    skipped_dirty = []
    skipped_locked = []
    skipped_diverged = []
    skipped_failed = []
    lookup_failed_count = 0
    skipped_other = 0

    for wt, (kind, reason) in results:
        if kind == "other":
            skipped_other += 1
        elif kind == "lookup-failed":
            skipped_failed.append((wt, reason or "unknown"))
            lookup_failed_count += 1
        elif kind == "verify-failed":
            skipped_failed.append((wt, reason or "unknown"))
        elif kind == "diverged":
            skipped_diverged.append(wt)
        elif is_worktree_dirty(wt["path"]):
            skipped_dirty.append(wt)
        elif _is_worktree_locked(wt["path"], git_dir):
            skipped_locked.append(wt)
        else:
            to_remove.append(wt)

    # Deterministic order for output and tests
    to_remove.sort(key=lambda wt: wt["branch"].lower())
    skipped_dirty.sort(key=lambda wt: wt["branch"].lower())
    skipped_locked.sort(key=lambda wt: wt["branch"].lower())
    skipped_diverged.sort(key=lambda wt: wt["branch"].lower())
    skipped_failed.sort(key=lambda item: item[0]["branch"].lower())

    return MergedRmPlan(
        to_remove=to_remove,
        skipped_dirty=skipped_dirty,
        skipped_locked=skipped_locked,
        skipped_diverged=skipped_diverged,
        skipped_failed=skipped_failed,
        lookup_failed_count=lookup_failed_count,
        skipped_other=skipped_other,
    )


def print_merged_rm_plan(plan: MergedRmPlan, git_dir: str) -> None:
    """Print the bulk removal plan to stderr."""
    total = (
        len(plan.to_remove)
        + len(plan.skipped_dirty)
        + len(plan.skipped_locked)
        + len(plan.skipped_diverged)
        + len(plan.skipped_failed)
        + plan.skipped_other
    )

    if total == 0:
        print("No worktrees found.", file=sys.stderr)
        return

    if (
        not plan.to_remove
        and not plan.skipped_dirty
        and not plan.skipped_locked
        and not plan.skipped_diverged
        and not plan.skipped_failed
    ):
        print("No worktrees with merged PRs to remove.", file=sys.stderr)
        return

    if plan.to_remove:
        print(
            f"\nWill remove {len(plan.to_remove)} worktree(s) with merged PRs:",
            file=sys.stderr,
        )
        for wt in plan.to_remove:
            print(f"  {wt['branch']}", file=sys.stderr)

    if plan.skipped_dirty:
        print(
            f"\nSkipping: dirty worktree ({len(plan.skipped_dirty)}):",
            file=sys.stderr,
        )
        for wt in plan.skipped_dirty:
            print(f"  {wt['branch']}  [dirty]", file=sys.stderr)

    if plan.skipped_locked:
        print(
            f"\nSkipping: locked worktree ({len(plan.skipped_locked)}):",
            file=sys.stderr,
        )
        for wt in plan.skipped_locked:
            print(f"  {wt['branch']}  [locked]", file=sys.stderr)

    if plan.skipped_diverged:
        print(
            "\nSkipping: merged PR but local commits not in the PR "
            f"({len(plan.skipped_diverged)}):",
            file=sys.stderr,
        )
        for wt in plan.skipped_diverged:
            print(
                f"  {wt['branch']}  [local commits not in merged PR]", file=sys.stderr
            )

    if plan.skipped_failed:
        print(
            f"\nWarning: could not check PR state for {len(plan.skipped_failed)} "
            "worktree(s):",
            file=sys.stderr,
        )
        for wt, reason in plan.skipped_failed:
            print(f"  {wt['branch']}  ({reason})", file=sys.stderr)

    if plan.skipped_other:
        print(
            f"\nSkipping {plan.skipped_other} worktree(s) without a merged PR.",
            file=sys.stderr,
        )


def execute_merged_rm_plan(plan: MergedRmPlan, git_dir: str) -> bool:
    """Remove the planned worktrees and their local branches.

    Returns True if every worktree was fully removed (worktree + branch),
    False if anything failed. Failures are isolated per worktree and
    reported in a summary at the end.
    """
    failures: List[Tuple[str, str]] = []

    # If the shell's cwd is inside a worktree being removed, move out first and
    # emit a trailing `cd` line on stdout for the shell wrapper to honor.
    safe_dir: Optional[str] = None
    for wt in plan.to_remove:
        safe_dir = _get_safe_dir_if_needed(wt["path"], git_dir)
        if safe_dir:
            break
    if safe_dir:
        print(
            "Note: You're in a worktree being removed. "
            f"Will change to {safe_dir} after removal.",
            file=sys.stderr,
        )
        os.chdir(safe_dir)

    print("\nRemoving worktrees...", file=sys.stderr)
    for wt in plan.to_remove:
        path = wt["path"]
        branch = wt["branch"]
        print(f"\n{branch}:", file=sys.stderr)

        # Re-check dirtiness to avoid a TOCTOU race (changed since planning)
        if is_worktree_dirty(path):
            print("  Skipping: worktree became dirty since planning", file=sys.stderr)
            failures.append((branch, "dirty since planning"))
            continue

        # Re-check the branch tip to avoid a TOCTOU race: a commit made after
        # planning (e.g. while the prompt was open) must not be destroyed by
        # the `git branch -D` below. The worktree's reflog goes away with the
        # worktree, so such a commit would be hard to recover.
        planned_tip = wt.get("tip")
        if planned_tip:
            try:
                current_tip = run_git_quiet(
                    ["rev-parse", f"refs/heads/{branch}"], git_dir
                ).stdout.strip()
            except subprocess.CalledProcessError:
                current_tip = None
            if current_tip != planned_tip:
                print("  Skipping: branch changed since planning", file=sys.stderr)
                failures.append((branch, "branch changed since planning"))
                continue

        try:
            run_git_command(["worktree", "remove", path], git_dir, capture=False)
            print("  Removed worktree", file=sys.stderr)
        except subprocess.CalledProcessError as e:
            error_msg = e.stderr.strip() if e.stderr else str(e)
            print(f"  Failed to remove worktree: {error_msg}", file=sys.stderr)
            failures.append((branch, "worktree removal failed"))
            continue

        # The PR is merged, so force-delete the branch (handles squash/rebase
        # merges where `git branch -d` would refuse).
        try:
            run_git_command(["branch", "-D", branch], git_dir, capture=False)
            print(f"  Deleted branch '{branch}'", file=sys.stderr)
        except subprocess.CalledProcessError as e:
            error_msg = e.stderr.strip() if e.stderr else str(e)
            print(f"  Failed to delete branch: {error_msg}", file=sys.stderr)
            failures.append((branch, "branch deletion failed"))

    if failures:
        fully_removed = len(plan.to_remove) - len(failures)
        print("\nSummary:", file=sys.stderr)
        for branch, reason in failures:
            print(f"  Failed: {branch} ({reason})", file=sys.stderr)
        print(
            f"  {fully_removed} of {len(plan.to_remove)} worktree(s) fully removed.",
            file=sys.stderr,
        )

    # Last stdout line for the shell wrapper (cd protocol); omitted when not needed
    if safe_dir:
        print(f"cd {safe_dir}")

    return not failures


def remove_merged_worktrees(
    git_dir: str, yes: bool = False, plan_only: bool = False
) -> int:
    """Bulk-remove worktrees whose GitHub PRs are merged.

    Args:
        git_dir: Path to the git directory.
        yes: Skip the confirmation prompt.
        plan_only: Only print the plan, don't execute.

    Returns:
        Exit code: 0 on success (including nothing to do), 1 on failure.
    """
    if shutil.which("gh") is None:
        print(
            "Error: gh CLI not found. `gwt rm --merged` needs gh to check PR states.",
            file=sys.stderr,
        )
        print(
            "hint: Install gh, or remove worktrees individually with "
            "`gwt rm <branch>`.",
            file=sys.stderr,
        )
        return 1

    plan = create_merged_rm_plan(git_dir)
    print_merged_rm_plan(plan, git_dir)

    total_worktrees = (
        len(plan.to_remove)
        + len(plan.skipped_dirty)
        + len(plan.skipped_locked)
        + len(plan.skipped_diverged)
        + len(plan.skipped_failed)
        + plan.skipped_other
    )
    if total_worktrees and plan.lookup_failed_count == total_worktrees:
        # Every PR lookup failed: nothing was checked, nothing was removed
        print(
            "Error: PR lookup failed for all worktrees (check gh auth/network). "
            "Nothing was removed.",
            file=sys.stderr,
        )
        return 1

    if not plan.to_remove:
        return 0
    if plan_only:
        return 0

    if not yes:
        print("", file=sys.stderr)
        if not prompt_yes_no("Proceed?"):
            print("Aborted.", file=sys.stderr)
            return 0

    return 0 if execute_merged_rm_plan(plan, git_dir) else 1
