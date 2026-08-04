# 👻 Phantom Spend — Multi-Cloud Agentic AI Cost Intelligence Platform

👋 **Welcome!** If you are here from LinkedIn or just exploring the repository, this guide will walk you through exactly what this project is, why it was built, and how you can run it on your own machine—even if you are completely new to some of these technologies.

---

## 📖 What is Phantom Spend?

Cloud computing is expensive. When companies use AWS, Azure, or Google Cloud (GCP), they often overprovision resources (like buying a massive server when a tiny one would do). 

**Phantom Spend** is a platform that automatically finds this wasted money ("phantom spend") across all three major clouds. However, unlike traditional AI tools that might "guess" or "hallucinate" incorrect dollar amounts or recommend dangerous server downsizes, Phantom Spend uses a **Multi-Agent Swarm** backed by a **Deterministic Math Engine**.

This means the AI finds the waste, but strict Python code calculates the exact pennies saved by querying live Cloud Pricing APIs, and an AI "DevOps Risk Agent" makes sure the downgrade won't crash your production application.

---

## 🏗️ Architecture Overview

Here is a visual map of how the system works from end-to-end:

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                          Phantom Spend AI Platform                          │
│                                                                             │
│  ┌──────────────────────┐    ┌──────────────────────┐    ┌───────────────┐  │
│  │     AWS Cloud        │    │    Azure Cloud       │    │  Google Cloud │  │
│  │ (EKS, RDS, S3, EC2)  │    │ (AKS, PostgreSQL, VM)│    │ (GKE, SQL, CE)│  │
│  └──────────┬───────────┘    └──────────┬───────────┘    └───────┬───────┘  │
│             │                           │                        │          │
│  ┌──────────▼───────────┐    ┌──────────▼───────────┐    ┌───────▼───────┐  │
│  │     AWS Scanner      │    │    Azure Scanner     │    │  GCP Scanner  │  │
│  │ (boto3, Cost Explorer│    │ (az cli, Retail API) │    │ (Billing API) │  │
│  └──────────┬───────────┘    └──────────┬───────────┘    └───────┬───────┘  │
│             └───────────────────────────┼────────────────────────┘          │
│                                         ▼                                   │
│                        ┌─────────────────────────────────┐                  │
│                        │       Multi-Agent AI Core       │                  │
│                        │                                 │                  │
│                        │  1. Data Engineer Agent (Find)  │                  │
│                        │  2. Deterministic Math Engine   │                  │
│                        │  3. DevOps Risk Agent (Assess)  │                  │
│                        │  4. Reviewer Agent (Synthesize) │                  │
│                        └────────────────┬────────────────┘                  │
│                                         ▼                                   │
│                        ┌─────────────────────────────────┐                  │
│                        │       React Dashboard UI        │                  │
│                        └─────────────────────────────────┘                  │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 🧠 How It Works (The Agentic Pipeline)

When AI meets Cloud FinOps, the biggest risk is that the AI hallucinates financial numbers or recommends dangerous infrastructure downsizes that cause production outages. Phantom Spend solves this by breaking the problem into a 4-step pipeline:

1. **The Data Engineer Agent**: Scans your cloud environments (AWS, Azure, GCP) to identify idle, unattached, or severely overprovisioned resources (e.g. 8-core Databases sitting in a dev environment).
2. **The Deterministic Math Engine (Python)**: Intercepts the LLM's raw recommendations. Instead of letting the AI guess the savings, this Python engine queries live Cloud Pricing APIs to calculate exact, mathematically verified dollar savings.
3. **The DevOps Risk Agent**: Evaluates the risk of the proposed downsize. It analyzes burst capacity, high availability needs, and memory pressure before clearing a recommendation. If a database is critical for production, this agent stops the downgrade.
4. **The Reviewer Agent**: Synthesizes the exact math and risk assessments into actionable, human-readable insights for the beautiful FinOps dashboard.

---

## 💻 Tech Stack (Why we chose these tools)

- **Frontend**: **React, TypeScript, Vite, TailwindCSS** — Used to build a lightning-fast, beautiful, and responsive dashboard.
- **Backend**: **Python, FastAPI** — Chosen because Python is the undisputed king of AI integrations, and FastAPI provides high-performance API routing.
- **AI/LLM**: **Google Gemini 3.1 Pro** — Handles the complex reasoning required to analyze cloud architecture (via the `google-genai` SDK).
- **Infrastructure**: **Terraform** — Infrastructure as Code (IaC) to rapidly provision enterprise-grade VPCs, Kubernetes Clusters, and Databases across AWS, Azure, and GCP.
- **Database**: **PostgreSQL** — Used to store the historical analysis reports natively.

---

## 🚀 Quick Start (Run it Locally)

Want to run the Phantom Spend dashboard on your local machine? Follow these foolproof steps.

### Prerequisites
Before you start, make sure you have installed on your computer:
1. [Python](https://www.python.org/downloads/) (Version 3.10 or higher)
2. [Node.js](https://nodejs.org/) (Version 18 or higher)
3. A free [Google Gemini API Key](https://aistudio.google.com/app/apikey)

### 1. Clone the repository
Open your terminal and run:
```bash
git clone https://github.com/krishguptakg1331/Phantom-Spend.git
cd Phantom-Spend
```

### 2. Setup the Backend (FastAPI + Python)
The backend manages the AI swarm and interfaces with the multi-cloud pricing APIs.
```bash
cd Backend

# Create a virtual environment (this isolates your Python packages)
python3 -m venv .venv

# Activate the virtual environment
# On Mac/Linux:
source .venv/bin/activate  
# On Windows Command Prompt:
.venv\Scripts\activate

# Install the required Python packages
pip install -r requirements.txt

# Configure your environment variables
cp .env.example .env
```
👉 **Crucial Step:** Open the `.env` file in your text editor and add your Gemini API Key where it says `GEMINI_API_KEY=your_key_here`.

```bash
# Start the backend server
uvicorn main:app --reload --port 8000
```
*Leave this terminal open. The backend is now running at `http://localhost:8000`.*

### 3. Setup the Frontend (React + Vite)
Open a **brand new terminal window**, and navigate to the frontend folder.
```bash
cd Phantom-Spend/frontend

# Install the Node.js dependencies
npm install

# Start the frontend development server
npm run dev
```
*You will see a local link provided in your terminal (usually `http://localhost:5173`). Click it to view the dashboard!*

---

## 📂 File Structure

For those curious about how the code is organized:

```text
.
├── Backend/                   # Python FastAPI & AI Agents
│   ├── main.py                # FastAPI entry point
│   ├── requirements.txt       # Python dependencies
│   ├── core/                  # Core modules (auth, db initialization)
│   ├── services/
│   │   ├── agent/             # Multi-Agent LLM optimization logic (Gemini)
│   │   ├── aws/               # AWS resource scanning and pricing API logic
│   │   ├── azure/             # Azure resource scanning and Retail pricing API
│   │   ├── gcp/               # GCP resource scanning and Billing API
│   │   └── cost_detector.py   # Heuristic cost detection logic
│   ├── data/                  # Static caching (regions, pricing fallbacks)
│   └── scripts/               # Utility scripts
│
├── frontend/                  # React & Vite Dashboard
│   ├── package.json           # Node dependencies
│   ├── vite.config.ts         # Vite configuration
│   └── src/
│       ├── main.tsx           # React entry point
│       ├── App.tsx            # Main application router
│       ├── components/        # Reusable UI components (Navbar, ProgressTracker)
│       └── pages/             # App views (Dashboard, Report, Login, Signup)
│
└── terraform/                 # Multi-Cloud Infrastructure as Code
    ├── aws/                   # AWS Infrastructure (VPC, EKS, RDS, S3)
    ├── azure/                 # Azure Infrastructure (VNet, AKS, Postgres, Blob)
    └── gcp/                   # GCP Infrastructure (VPC, GKE, Cloud SQL, Storage)
```

## 🔒 Sensitive Values & Secrets
**Security Warning:** Never commit API Keys, Cloud Provider secrets (e.g. Azure Client Secrets, AWS Keys), or database passwords to version control. Always utilize `.env` files for application secrets and `.tfvars` for terraform configurations.
