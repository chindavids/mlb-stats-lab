# mlb-stats-lab
Injestion and analysis tools for MLB from ESPN Client API

# MLB Stats Lab

## Local Environment Setup

This project uses a localized Python virtual environment to manage dependencies and avoid conflicts with the system-level Python installation. 

### Prerequisites
Ensure you have `venv` installed on your system. If you are on Ubuntu/WSL and using Python 3.10, you can install it via:
```bash
sudo apt update
sudo apt install python3.10-venv

Installation Steps

1. Create the Virtual Environment
From the root of the project directory (mlb-stats-lab), run:
Bash

```bash
python3 -m venv venv
```

2. Activate the Environment
You must activate the virtual environment every time you open a new terminal session to work on this project.
Bash

```bash
source venv/bin/activate
```

(Your terminal prompt should now show (venv) at the beginning of the line.)

3. Install the Package and Dependencies
Install the project in editable mode. This command will also automatically pull in required dependencies (like Pandas, SQLAlchemy, and Streamlit) listed in setup.py:
Bash

```bash
pip install -e .

#or pip install -r requirements.txt
```

Deactivating

When you are finished working, you can exit the virtual environment by simply running:
Bash

```bash
deactivate
```

## Start the VcXsrv (Xlaunch) when you need to have a GUI output for the WSL