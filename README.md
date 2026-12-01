# Loom & Living · Java 21 Spring Boot backend

Three independently runnable microservices. The `contracts` module contains shared Java records.

| Service | Port | Responsibilities |
| --- | --- | --- |
| Catalog | 8081 | Products, transactional Excel imports by SKU, prices and stock |
| Cart | 8082 | Cart quantities and revisions |
| Orders | 8083 | Cash-on-delivery checkout and order history |

## Run only the backend

Install **JDK 21** and **Maven 3.9+**. From this folder, run `mvn package`. Then start each command in a separate terminal from this folder:

```bash
java -jar catalog/target/catalog-1.0.0.jar
java -jar cart/target/cart-1.0.0.jar
java -jar orders/target/orders-1.0.0.jar
```

Services bind to loopback and store their H2 databases in `data/` by default. To use your existing local catalog, carts or orders, set `LOOM_DATA_DIR` to the original project's absolute data folder before starting the services.

The Catalog Studio uses `POST /api/products/import` for bulk writes. The catalog validates the batch, creates new SKUs, and updates existing ones in a single transaction. Upload stock represents the total available quantity. A blank image field preserves the current photo or assigns the storefront placeholder to a new SKU. The existing single-product publishing route still works.

`LOOM_WRITE_KEY` must match between Catalog and Python Catalog Studio. `LOOM_SERVICE_KEY` must match across the three Java services. Default credentials are intended for a local demo.

## Run all three packages together

Extract the three ZIPs into the same parent directory so `loom-backend`, `loom-storefront`, and `loom-python-studio` are siblings. Run `mvn package` here, install the frontend dependencies with `npm ci` and build with `npm run build` in `loom-storefront`, then install the Python dependencies from the studio archive's `requirements.txt`. From this folder, using the Python environment with those dependencies installed, run `python run.py`. If migrating existing data, use `python run.py --data /path/to/original/data` to preserve databases and uploaded photos.

Open the storefront at <http://127.0.0.1:5173> and the studio at <http://127.0.0.1:8090>. Stop the stack with Ctrl+C.

## Repeat the end-to-end tests

With the sibling folders built and the services stopped, use the Python environment with the studio dependencies installed.

```bash
python -m pip install playwright==1.65.2
python -m playwright install chromium
python tests/e2e.py
```

Optionally set `LOOM_CHROMIUM` to the path of an existing Chromium executable. The suite uses temporary data and verifies the Excel-to-storefront flow, cart and checkout, stock conflicts, and persistence.
