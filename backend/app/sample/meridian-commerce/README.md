# Meridian Commerce

Meridian Commerce is a sample FastAPI service for placing orders, reserving inventory,
and coordinating payment authorization. CodeAtlas bundles this repository for walkthroughs.

## Request lifecycle

1. The orders router authenticates the caller and validates the order request.
2. The request-scoped database session opens through the dependency in `meridian/db/session.py`.
3. The order service validates quantities and locks available inventory before reserving stock.
4. The payment service authorizes the order through its gateway boundary.
5. The service records the order, inventory update and payment reference inside one transaction.

The authentication route issues short-lived bearer tokens. Protected routes decode those
tokens before reading tenant data. The payment gateway is configured by the application
at startup. Requests requiring an unavailable gateway return a service error.

The `Order` and `InventoryItem` models use SQLAlchemy. Configure the database and token
signing settings via the environment. Initialize a database schema through Alembic for a
real deployment.
