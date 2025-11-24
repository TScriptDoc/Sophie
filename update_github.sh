#!/bin/bash

# Script to automate updating the GitHub repository

# 1. Ask for a commit message
echo "Enter a description of your changes (commit message):"
read commit_message

# Check if the message is empty
if [ -z "$commit_message" ]; then
  echo "Error: Commit message cannot be empty."
  exit 1
fi

# 2. Add all changes
echo "Adding files..."
git add .

# 3. Commit changes
echo "Committing changes..."
git commit -m "$commit_message"

# 4. Push to GitHub
echo "Pushing to GitHub..."
git push

echo "-----------------------------------"
echo "Done! Changes uploaded successfully."