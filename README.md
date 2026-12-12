# StorageManagement API

Flask API for storage management with Docker support.

## Prerequisites

- Docker installed on your system

## Quick Start

### Build and run with Docker:

```bash
# Build the image
docker build -t storage-management .

# Run the container
docker run -d --name storage-management -p 5000:5000 --add-host=host.docker.internal:host-gateway storage-management
```

### Rebuild and restart (after code changes):

```bash
docker stop storage-management
docker rm storage-management
docker build -t storage-management .
docker run -d --name storage-management -p 5000:5000 storage-management
```

### Stop the container:

```bash
docker stop storage-management
```

### Check running containers:

```bash
docker ps
```

### Or with docker-compose (create docker-compose.yml):

```yaml
version: '3.8'
services:
  api:
    build: .
    ports:
      - "5000:5000"
    environment:
      - DB_SERVER=host.docker.internal
      - DB_PORT=1433
      - DB_USER=kishan2
      - DB_PASSWORD=kishan
      - DB_NAME=Data2627
      - STORAGE_DB_NAME=sgpata
```

## Endpoints

- **GET /transactions** - Fetch transactions by FeedNo
  - Query param: `feedNoStartingLetter` (required)
  - Example: `http://localhost:5000/transactions?feedNoStartingLetter=A`

- **GET /invoiceproducts** - Fetch invoice products by TranId
  - Query param: `TranId` (required)
  - Example: `http://localhost:5000/invoiceproducts?TranId=1`

- **GET /getproductsbyincoiveno** - Fetch products for an invoice by FeedNo
  - Query param: `feedNo` (required)
  - Example: `http://localhost:5000/getproductsbyincoiveno?feedNo=G050116`

- **GET /data** - Fetch product details
  - Query param: `name` (required)
  - Example: `http://localhost:5000/data?name=pantocid`

- **GET /getbatches** - Fetch batches for a product (includes TotalQty)
  - Query param: `prodid` (required)
  - Example: `http://localhost:5000/getbatches?prodid=1`

- **GET /productdetails** - Fetch every product (RndId and Name)
  - Example: `http://localhost:5000/productdetails`

- **GET /billauditing** - Audit an invoice for MRP changes
  - Query param: `invoice` (required, the purchase feed number)
  - Example: `http://localhost:5000/billauditing?invoice=G050116`
  - Returns a flat list of `[new batch, old batch]` pairs for every batch in the
    invoice whose MRP differs from the earlier batch of the same product that it
    superseded (a different feed number, an earlier purchase date, and a
    different batch number).

- **GET /billauditing/checkfordiscount** - Audit an invoice for a wrong retail margin
  - Query param: `invoice` (required)
  - Example: `http://localhost:5000/billauditing/checkfordiscount?invoice=G050116`
  - Returns the invoice batches that were not billed at the expected 1/5 (20%)
    discount off MRP and whose calculated retail margin is 21% or more. Each row
    also carries `ExpectedBillPrice` and `CalculatedRetMargin`.

- **GET /getstorageitems** - Fetch storage items for a slot
  - Query param: `slot` (required, for example `S1` or `S2`)
- **POST /addtostorage** - Add one product to storage
- **DELETE /removestorageitem** - Remove a storage item
  - Query param: `id` (required)

- **POST /register** - Register a user in `sgpdata.users`
  - Body: `{"name":"Ramesh Kumar","phonenumber":"9876543210","email":"user@example.com","password":"secret"}`
  - `name` is the display name shown against the invoices that user handles. It
    is required by the app but optional here, falling back to the email local
    part when blank.
- **POST /authorize** - Authorize a registered user
  - Body: `{"phonenumber":"9876543210","password":"secret"}`
  - Returns `name` alongside `phonenumber`, `email`, `roleid` and `rolename`.

- **POST /migrate** - Apply the invoice-handler schema
  - Idempotent. Adds `users.name` and creates `invoice_handlers`. The endpoints
    below also apply it on demand, so this is only needed to run it up front.

- **GET /invoicehandler** - Who is currently handling one invoice
  - Query param: `feedno` (required)
  - `{"feedno":"G050117","handler":{"phonenumber":"...","name":"Ramesh Kumar","claimedat":"..."}}`
  - `handler` is `null` when nobody holds the invoice.

- **GET /invoicehandlers** - Every invoice that currently has a user on it
  - Returns a flat list of `{"feedno","phonenumber","name","claimedat"}`.

- **POST /invoicehandler/claim** - Take an invoice on
  - Body: `{"phonenumber":"9876543210","feedno":"G050117","name":"Ramesh Kumar"}`
  - A user holds at most one invoice: claiming a new one releases the previous
    claim in the same request.

- **POST /invoicehandler/release** - Put an invoice back
  - Body: `{"phonenumber":"9876543210","feedno":"G050117"}`
  - `feedno` is optional. When given, the claim is only released if it is still
    the one the user holds, so a late release from a replaced screen cannot
    clear a newer claim.

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| DB_SERVER | host.docker.internal | Database server address |
| DB_PORT | 1433 | Database port |
| DB_USER | kishan2 | Database username |
| DB_PASSWORD | kishan | Database password |
| DB_NAME | Data2627 | Database name |
| STORAGE_DB_NAME | sgpata | Storage database name |

Create the storage table in the `sgpata` database before using the storage endpoints:

```sql
CREATE TABLE storage_items (
  Id INT IDENTITY(1,1) PRIMARY KEY,
  BatchId BIGINT NOT NULL,
  ProdId INT NOT NULL,
  ProductName NVARCHAR(200) NOT NULL,
  CompanyName NVARCHAR(200),
  Mrp DECIMAL(10,2) DEFAULT 0,
  Qty DECIMAL(10,2) DEFAULT 0,
  Packing NVARCHAR(50),
  StorageCode NVARCHAR(20),
  Slot CHAR(2) NOT NULL,
  FeedNo NVARCHAR(50),
  AddedAt DATETIME DEFAULT GETDATE()
);

CREATE TABLE Roles (
    RoleId INT IDENTITY PRIMARY KEY,
    RoleName VARCHAR(50) NOT NULL UNIQUE,
    Description VARCHAR(255)
);

```

The invoice-handler schema is applied automatically the first time you call
`/migrate`, `/authorize`, `/register` or `/invoicehandler/claim`. To create it
by hand instead:

```sql
ALTER TABLE users ADD name NVARCHAR(100) NULL;

CREATE TABLE invoice_handlers (
    phonenumber VARCHAR(20) NOT NULL PRIMARY KEY,
    username NVARCHAR(100) NULL,
    feedno NVARCHAR(50) NOT NULL,
    claimedat DATETIME NOT NULL DEFAULT GETDATE()
);
```

`phonenumber` is the primary key on purpose: it caps each user at one invoice,
so opening a new invoice releases the old one in the same write. Existing users
have a `NULL` name, so their display name falls back to the part of their email
before the `@` until a name is set.

## Local Development (without Docker)

```bash
pip install -r requirements.txt
python app.py
```

"F:\react-native front-end\StorageApp2\Storage2" path of A React Native app code
 "F:\react-native front-end\Storage2-Electron" path of desktop app


