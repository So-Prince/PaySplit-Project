# PaySplit Backend

PaySplit is a backend platform for automated salary allocation.

The backend exposes APIs consumed by separate web and mobile applications.

## Technology Stack

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy
- Alembic
- Pytest

## Architecture

PaySplit uses a modular monolith architecture.

Business capabilities are organised into separate modules while sharing
one application deployment and PostgreSQL database.

## Project Setup

### 1. Clone the repository

```bash
git clone https://github.com/So-Prince/PaySplit-Project.git
cd PaySplit-Project