#!/bin/bash
set -e

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "=========================================================="
echo "  🚀 Publish Whisper Voice Typing to GitHub"
echo "=========================================================="
echo ""

# 1. Check if gh is authenticated
if ! gh auth status &>/dev/null; then
    echo "🔑 You are not logged into GitHub CLI yet."
    echo "Running 'gh auth login' now..."
    echo ""
    gh auth login
fi

echo ""
echo "✅ GitHub CLI is authenticated as:"
gh auth status

echo ""
read -p "Enter repository name (default: whisper-voice-typing): " REPO_NAME
REPO_NAME=${REPO_NAME:-whisper-voice-typing}

read -p "Make repository Public or Private? [public/private] (default: public): " VISIBILITY
VISIBILITY=${VISIBILITY:-public}

echo ""
echo "Creating GitHub repository: $REPO_NAME ($VISIBILITY)..."

# Ensure git is initialized and has initial commit
if [ ! -d ".git" ]; then
    git init -b main
    git add .
    git commit -m "Initial commit: Whisper Voice Typing for Linux"
fi

# Create and push using gh
gh repo create "$REPO_NAME" "--$VISIBILITY" --source=. --remote=origin --push

echo ""
echo "=========================================================="
echo "  🎉 Repository successfully published to GitHub!"
echo "=========================================================="
gh repo view --web || true
