#!/bin/bash

# Navigate to the application directory
cd /home/tiago/Projects/Sophie/

# Activate venv
source venv/bin/activate

# --- THE CLEAN FIX ---
# Tell Python "look for packages in the current directory"
export PYTHONPATH="."

# Run the 'sophie' package as a module
python3 -m sophie