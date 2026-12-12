from flask import Flask, jsonify, request
from productdetails_db import (
    claim_invoice,
    connect_to_database,
    connect_to_storage_database,
    ensure_handler_schema,
    fetch_all_products,
    fetch_batches_by_invoice,
    fetch_batches_by_products,
    fetch_data,
    fetch_first_batch_for_product,
    fetch_invoice_handler,
    fetch_invoice_handlers,
    product_already_stored,
    release_invoice,
    search_products,
)
from decimal import Decimal
from datetime import date, datetime
import traceback

from werkzeug.exceptions import HTTPException

app = Flask(__name__)

# Desktop (Electron) and browser clients load the app from an http://127.0.0.1
# origin, so the browser enforces CORS on every fetch. Native mobile builds are
# unaffected either way. The app never sends cookies, so a wildcard origin is safe.
CORS_ALLOW_METHODS = 'GET, POST, PUT, DELETE, OPTIONS'
CORS_ALLOW_HEADERS = 'Content-Type, Authorization'


@app.after_request
def add_cors_headers(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = CORS_ALLOW_METHODS
    response.headers['Access-Control-Allow-Headers'] = CORS_ALLOW_HEADERS
    response.headers['Access-Control-Max-Age'] = '86400'
    return response


@app.before_request
def handle_cors_preflight():
    if request.method == 'OPTIONS':
        return '', 204
    return None


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    """Return JSON (with CORS headers) for unhandled errors.

    Without this, debug mode serves Flask's HTML traceback page, which lacks the
    CORS headers added in `add_cors_headers`, so the renderer sees a browser
    CORS failure and only reports the generic "Failed to fetch".
    """
    if isinstance(error, HTTPException):
        return error
    traceback.print_exc()
    return jsonify({"error": f"{type(error).__name__}: {error}"}), 500



def _serialize_row(row_dict):
    for key, value in row_dict.items():
        if isinstance(value, Decimal):
            row_dict[key] = float(value)
        elif isinstance(value, (date, datetime)):
            row_dict[key] = value.isoformat()
    return row_dict


# GET /transactions - Latest 15 sale ('S') transactions whose FeedNo starts with the given letter.
@app.route('/transactions', methods=['GET'])
def get_transactions():
    feed_no_starting_letter = request.args.get('feedNoStartingLetter', type=str)

    if not feed_no_starting_letter:
        return jsonify({"error": "feedNoStartingLetter parameter is required"}), 400

    connection = connect_to_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT TOP 15
        Rndid, FeedDate, TranType, FeedNo, TcName, InvNo, NetAmt, TcPhone, AddDate
    FROM Tranmain
    WHERE Trantype = 'S' AND FeedNo LIKE %s
    ORDER BY FeedNo DESC;
    """
    cursor.execute(query, (feed_no_starting_letter + '%',))
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]

    cursor.close()
    connection.close()
    return jsonify(data)


# GET /recentinvoices - Sale invoices created in the last 1 hour, newest first (up to 200).
@app.route('/recentinvoices', methods=['GET'])
def get_recent_invoices():
    """Sales invoices created in the last 1 hour (read-only)."""
    connection = connect_to_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT TOP 200
        Rndid, FeedDate, TranType, FeedNo, TcName, InvNo, NetAmt, TcPhone, AddDate
    FROM Tranmain
    WHERE Trantype = 'S' AND AddDate >= DATEADD(minute, -60, GETDATE())
    ORDER BY FeedNo DESC;
    """
    cursor.execute(query)
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]

    cursor.close()
    connection.close()
    return jsonify(data)


# GET /invoiceproducts - Line items of one sale invoice, identified by TranId.
@app.route('/invoiceproducts', methods=['GET'])
def get_invoice_products():
    tran_id = request.args.get('TranId', type=int)

    if not tran_id:
        return jsonify({"error": "TranId parameter is required"}), 400

    connection = connect_to_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT TranId, ProdId, BatchId, Qty, Name, Packing, RackNo, ExComment
    FROM TranItem
    JOIN Product ON TranItem.ProdId = Product.RndId
    WHERE TranId = %s;
    """
    cursor.execute(query, (tran_id,))
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]

    cursor.close()
    connection.close()
    return jsonify(data)


# GET /purchase_info_api - Products (name, company, rack, ex-comment) of a purchase invoice by InvNo.
@app.route('/purchase_info_api', methods=['GET'])
def get_purchase_info():
    invoice_number = request.args.get('invno', type=str)

    if not invoice_number:
        return jsonify({"error": "invno parameter is required"}), 400

    connection = connect_to_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT
        Product.Name AS ProductName,
        Product.RackNo as storage1,
        Product.RndId AS ProductRndId,
        Product.ExComment As storage2,
        Company.Name AS CompanyName
    FROM TranMain
    JOIN TranItem ON TranItem.TranId = TranMain.RndId
    JOIN Product ON Product.RndId = TranItem.ProdId
    JOIN Company ON Company.RndId = Product.ComId
    WHERE TranMain.InvNo = %s
    ORDER BY Product.Name
    """
    cursor.execute(query, (invoice_number,))
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]

    cursor.close()
    connection.close()
    return jsonify(data)


# GET /getproductsbyincoiveno - Full purchase-invoice details for a FeedNo, ordered by rack.
@app.route('/getproductsbyincoiveno', methods=['GET'])
def get_products_by_invoice_no():
    feed_no = request.args.get('feedNo', type=str)

    if not feed_no:
        return jsonify({"error": "feedNo parameter is required"}), 400

    connection = connect_to_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT
        Product.RndId AS ProductRndId,
        Product.Name AS ProductName,
        Product.Packing,
        Product.Mrp,
        Product.Mrp_Old,
        Product.ComId,
        Product.RackNo AS storage1,
        Product.ExComment AS storage2,
        Company.RndId AS CompanyRndId,
        Company.Name AS CompanyName,
        TranItem.TranId,
        TranItem.ProdId,
        TranItem.BatchId,
        TranItem.Qty,
        TranMain.RndId AS TranMainRndId,
        TranMain.InvDate,
        TranMain.FeedNo,
        TranMain.AddDate,
        TranMain.NetAmt
    FROM TranMain
    INNER JOIN TranItem ON TranMain.RndId = TranItem.TranId
    INNER JOIN Product ON Product.RndId = TranItem.ProdId
    INNER JOIN Company ON Company.RndId = Product.ComId
    WHERE TranMain.FeedNo = %s
    ORDER BY Product.RackNo
    """
    cursor.execute(query, (feed_no,))
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]

    cursor.close()
    connection.close()
    return jsonify(data)


def _display_name(name, email, phonenumber):
    """The name to show for a user.

    Accounts registered before the `users.name` column existed have nothing in
    it, so fall back to the part of the email before the @ and then to the
    phone number. The legacy `users.name` column is a DATE, so a date value is
    never a usable display name and is ignored.
    """
    if isinstance(name, (date, datetime)):
        name = None
    if name and str(name).strip():
        return str(name).strip()
    if email and '@' in str(email):
        return str(email).split('@', 1)[0].strip()
    if phonenumber and str(phonenumber).strip():
        return str(phonenumber).strip()
    return 'Unknown user'


# POST /migrate - Idempotently apply the invoice-handler schema (users.name + invoice_handlers).
@app.route('/migrate', methods=['POST'])
def migrate():
    """Applies the invoice-handler schema. Safe to call more than once."""
    try:
        applied = ensure_handler_schema()
    except Exception as e:
        return jsonify({"error": f"Migration failed: {e}"}), 500

    if applied is None:
        return jsonify({"error": "Database connection failed"}), 500

    return jsonify({
        "success": True,
        "applied": applied,
        "message": (
            "Schema is up to date."
            if not applied
            else f"Applied: {', '.join(applied)}"
        ),
    })


# GET /invoicehandler - The user currently handling one invoice (by feedno), or null.
@app.route('/invoicehandler', methods=['GET'])
def get_invoice_handler():
    """The user currently handling one invoice, or null when nobody holds it."""
    feedno = request.args.get('feedno', type=str)

    if not feedno:
        return jsonify({"error": "feedno parameter is required"}), 400

    handler = fetch_invoice_handler(feedno)
    if not handler:
        return jsonify({"feedno": feedno, "handler": None})

    return jsonify({
        "feedno": handler['feedno'],
        "handler": {
            "phonenumber": handler['phonenumber'],
            "name": _display_name(
                handler['username'], None, handler['phonenumber']
            ),
            "claimedat": handler['claimedat'],
        },
    })


# GET /invoicehandlers - Every invoice that currently has a user assigned to it.
@app.route('/invoicehandlers', methods=['GET'])
def get_invoice_handlers():
    """Every invoice that currently has a user working on it."""
    handlers = fetch_invoice_handlers()
    return jsonify([
        {
            "feedno": row['feedno'],
            "phonenumber": row['phonenumber'],
            "name": _display_name(row['username'], None, row['phonenumber']),
            "claimedat": row['claimedat'],
        }
        for row in handlers
    ])


# POST /invoicehandler/claim - Assign a user to an invoice; a user can hold only one invoice.
@app.route('/invoicehandler/claim', methods=['POST'])
def claim_invoice_handler():
    """Marks a user as the one working on an invoice.

    A user holds at most one invoice, so claiming a new one releases the
    previous invoice automatically.
    """
    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    phonenumber = str(payload.get('phonenumber') or '').strip()
    feedno = str(payload.get('feedno') or '').strip()
    name = str(payload.get('name') or '').strip()

    if not phonenumber or not feedno:
        return jsonify({
            "error": "phonenumber and feedno are required",
        }), 400

    if not ensure_handler_schema_ok():
        return jsonify({"error": "Database connection failed"}), 500

    try:
        handler = claim_invoice(phonenumber, feedno, name or None)
    except Exception as e:
        return jsonify({"error": f"Could not claim invoice: {e}"}), 500

    if handler is None:
        return jsonify({"error": "Database connection failed"}), 500

    return jsonify({
        "success": True,
        "feedno": handler['feedno'],
        "handler": {
            "phonenumber": handler['phonenumber'],
            "name": _display_name(handler['username'], None, handler['phonenumber']),
            "claimedat": handler['claimedat'],
        },
    })


def ensure_handler_schema_ok():
    """Runs the schema migration, reporting whether the storage DB is usable."""
    try:
        return ensure_handler_schema() is not None
    except Exception as e:
        print("Handler schema migration failed:", e)
        return False


# POST /invoicehandler/release - Release an invoice so it shows as unhandled again.
@app.route('/invoicehandler/release', methods=['POST'])
def release_invoice_handler():
    """Releases an invoice so it shows as unhandled again."""
    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    phonenumber = str(payload.get('phonenumber') or '').strip()
    feedno = str(payload.get('feedno') or '').strip()

    if not phonenumber:
        return jsonify({"error": "phonenumber is required"}), 400

    try:
        released = release_invoice(phonenumber, feedno or None)
    except Exception as e:
        return jsonify({"error": f"Could not release invoice: {e}"}), 500

    if released is None:
        return jsonify({"error": "Database connection failed"}), 500

    return jsonify({
        "success": True,
        "released": bool(released),
    })


# GET /data - Products whose Name starts with the given name (quick lookup).
@app.route('/data', methods=['GET'])
def get_data():
    product_name = request.args.get('name', type=str)

    if not product_name:
        return jsonify({"error": "name parameter is required"}), 400

    data = fetch_data(product_name)
    return jsonify(data)


# GET /product/search - Look up products by code or name for manual storage entry.
@app.route('/product/search', methods=['GET'])
def search_product():
    """Looks a product up by code or name for manual entry into a storage.

    The client only ever picks a product, never a batch, so this resolves
    everything else the storage row needs.
    """
    query = request.args.get('query', type=str)
    if not query or not query.strip():
        return jsonify({"error": "query parameter is required"}), 400

    data = search_products(query)
    return jsonify([_serialize_row(row) for row in data])


# POST /product/addtostorage - Add a product to a slot by prodid, resolving product and batch server-side.
@app.route('/product/addtostorage', methods=['POST'])
def add_product_to_storage():
    """Adds one product to a storage slot, resolving its batch server-side."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    prod_id = payload.get('prodid')
    slot = str(payload.get('slot') or '').strip().upper()

    if prod_id in (None, ''):
        return jsonify({"error": "prodid is required"}), 400
    if slot not in ('S1', 'S2'):
        return jsonify({"error": "slot must be S1 or S2"}), 400

    try:
        prod_id = int(prod_id)
    except (TypeError, ValueError):
        return jsonify({"error": "prodid must be a number"}), 400

    occupied = product_already_stored(prod_id)
    if occupied:
        return jsonify({
            "error": "Product already exists",
            "slot": occupied,
        }), 409

    matches = search_products(str(prod_id))
    product = next(
        (row for row in matches if int(row['RndId']) == prod_id), None
    )
    if not product:
        return jsonify({"error": "Product not found"}), 404

    batch = fetch_first_batch_for_product(prod_id)
    if not batch:
        return jsonify({
            "error": "No batch with stock available for this product",
        }), 409

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    INSERT INTO storage_items
        (BatchId, ProdId, ProductName, CompanyName, Mrp, Qty, Packing,
         StorageCode, Slot, FeedNo)
    OUTPUT INSERTED.Id
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    try:
        cursor.execute(
            query,
            (
                batch['RndId'],
                prod_id,
                product['Name'],
                product.get('CompanyName') or product.get('ComShName') or '',
                product['Mrp'],
                batch['Qty'],
                batch['Packing'] or product.get('Packing') or '',
                product.get('RackNo') or '',
                slot,
                batch.get('PurFeedNo') or '',
            ),
        )
        new_id = cursor.fetchone()[0]
        connection.commit()
    except Exception:
        connection.rollback()
        cursor.close()
        connection.close()
        raise
    cursor.close()
    connection.close()

    return jsonify({
        "success": True,
        "id": new_id,
        "slot": slot,
        "batchid": batch['RndId'],
        "batchno": batch.get('BatchNo') or '',
        "qty": _to_float(batch.get('Qty')),
    }), 201


# GET /getbatches - In-stock batches of a product (prodid) plus their total quantity.
@app.route('/getbatches', methods=['GET'])
def get_batches():
    prodid = request.args.get('prodid')

    if not prodid:
        return jsonify({"error": "prodid parameter is required"}), 400

    connection = connect_to_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT RndId, ProdId, batchno, Qty, Packing, mrp, Purdate, Expmonth, Expyear
    FROM Batch
    WHERE ProdId = %s AND Qty > 0
    ORDER BY Expmonth, Expyear ASC
    """
    cursor.execute(query, (prodid,))
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]
    today = date.today()
    for batch in data:
        purchase_date = date.fromisoformat(batch["Purdate"][:10])
        batch["DaysFromPurchaseDate"] = (today - purchase_date).days
        batch["MonthsLeftToExpire"] = (
            (batch["Expyear"] - today.year) * 12
            + batch["Expmonth"]
            - today.month
        )
    total_qty = sum(row["Qty"] for row in data)

    cursor.close()
    connection.close()
    return jsonify({"TotalQty": total_qty, "Batches": data}), 200


# A batch is flagged as "wrong retail margin" when it is not sold at the
# expected 1/5 (20%) discount off MRP *and* the real retail margin is at
# least RETAIL_MARGIN_THRESHOLD percent.
DISCOUNT_DIVISOR = 5
RETAIL_MARGIN_THRESHOLD = 21
MONEY_TOLERANCE = 0.01
# MRP-variation audit only: a change smaller than one whole rupee (e.g.
# 100.00 -> 100.50) is a decimal-only difference and is not reported.
MRP_DECIMAL_IGNORE_THRESHOLD = 1.0


def _to_float(value):
    if value is None:
        return 0.0
    return float(value)


def _expected_discounted_price(mrp):
    """MRP after the standard 1/5 discount, e.g. 100 -> 80."""
    price = _to_float(mrp)
    return price - (price / DISCOUNT_DIVISOR)


def _calculated_retail_margin(mrp, bill_price):
    """Retail margin percentage derived from MRP and the billed price."""
    mrp_value = _to_float(mrp)
    if not mrp_value:
        return 0.0
    return ((mrp_value - _to_float(bill_price)) / mrp_value) * 100


def _has_expected_discount(batch):
    expected = _expected_discounted_price(batch["Mrp"])
    return abs(expected - _to_float(batch["BillPrice"])) < MONEY_TOLERANCE


def _is_old_batch_of(invoice, candidate, new_batch):
    """An earlier purchase of the same product that this invoice superseded.

    `candidate` must be a batch of the same product, belong to another feed
    number, have been purchased before the invoice batch, and carry a
    different batch number.
    """
    # Same-product guard: mirror the reference implementation, which looks up
    # prior batches per product (Batch.ProdId). Without this the candidate
    # list, built from every product on the invoice, could pair a product with
    # another product's older batch.
    if candidate["ProdId"] != new_batch["ProdId"]:
        return False

    if candidate["RndId"] == new_batch["RndId"]:
        return False

    candidate_feed_no = candidate["PurFeedNo"]
    if candidate_feed_no and candidate_feed_no.lower() == invoice.lower():
        return False

    if candidate["Purdate"] is None or new_batch["Purdate"] is None:
        return False

    if candidate["Purdate"] >= new_batch["Purdate"]:
        return False

    return candidate["batchno"] != new_batch["batchno"]


# GET /productdetails - Every product (RndId and Name) for selection lists.
@app.route('/productdetails', methods=['GET'])
def get_product_details():
    data = fetch_all_products()
    return jsonify([_serialize_row(row) for row in data])


# GET /billauditing - Invoice batches whose MRP changed, paired with the earlier batch they replaced.
@app.route('/billauditing', methods=['GET'])
def bill_auditing():
    """Pair every invoice batch whose MRP changed against the batch it replaced.

    The response is a flat list of `[new batch, old batch]` pairs, newest
    purchase first, so the client can walk it two rows at a time.
    """
    invoice = request.args.get('invoice', type=str)

    if not invoice:
        return jsonify({"error": "invoice parameter is required"}), 400

    invoice_batches = fetch_batches_by_invoice(invoice)
    product_batches = fetch_batches_by_products(
        {batch["ProdId"] for batch in invoice_batches}
    )

    compared_batches = []
    for new_batch in invoice_batches:
        old_batch = next(
            (
                candidate
                for candidate in product_batches
                if _is_old_batch_of(invoice, candidate, new_batch)
            ),
            None,
        )

        if not old_batch:
            continue

        # Ignore decimal-only MRP differences; require at least one whole rupee.
        if (
            abs(_to_float(old_batch["Mrp"]) - _to_float(new_batch["Mrp"]))
            < MRP_DECIMAL_IGNORE_THRESHOLD
        ):
            continue

        compared_batches.append(_serialize_row(dict(new_batch)))
        compared_batches.append(_serialize_row(dict(old_batch)))

    return jsonify(compared_batches)


# GET /billauditing/checkfordiscount - Invoice batches not billed at the expected 1/5 discount.
@app.route('/billauditing/checkfordiscount', methods=['GET'])
def check_for_discount():
    """Invoice batches whose retail margin does not match the 1/5 discount."""
    invoice = request.args.get('invoice', type=str)

    if not invoice:
        return jsonify({"error": "invoice parameter is required"}), 400

    flagged_batches = []
    for batch in fetch_batches_by_invoice(invoice):
        if _has_expected_discount(batch):
            continue

        retail_margin = _calculated_retail_margin(batch["Mrp"], batch["BillPrice"])
        if retail_margin < RETAIL_MARGIN_THRESHOLD:
            continue

        flagged = _serialize_row(dict(batch))
        flagged["ExpectedBillPrice"] = _expected_discounted_price(batch["Mrp"])
        flagged["CalculatedRetMargin"] = retail_margin
        flagged_batches.append(flagged)

    return jsonify(flagged_batches)


# GET /getstorageitems - Items stored in a slot (S1/S2), newest first.
@app.route('/getstorageitems', methods=['GET'])
def get_storage_items():
    slot = request.args.get('slot', type=str)

    if not slot:
        return jsonify({"error": "slot parameter is required"}), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    SELECT Id, BatchId, ProdId, ProductName, CompanyName, Mrp, Qty,
           Packing, StorageCode, Slot, FeedNo, AddedAt
    FROM storage_items
    WHERE Slot = %s
    ORDER BY Id DESC
    """
    cursor.execute(query, (slot,))
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [_serialize_row(dict(zip(columns, row))) for row in rows]

    cursor.close()
    connection.close()
    return jsonify(data)


# POST /addtostorage - Insert a storage item from a full payload, rejecting a product already stored.
@app.route('/addtostorage', methods=['POST'])
def add_to_storage():
    product = request.get_json(silent=True)
    required_fields = (
        'batchid', 'prodid', 'productname', 'companyname', 'mrp', 'qty',
        'packing', 'storagecode', 'slot', 'feedno',
    )

    if not isinstance(product, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    missing_fields = [field for field in required_fields if field not in product]
    if missing_fields:
        return jsonify({
            "error": "Missing required fields",
            "fields": missing_fields,
        }), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    query = """
    INSERT INTO storage_items
        (BatchId, ProdId, ProductName, CompanyName, Mrp, Qty, Packing,
         StorageCode, Slot, FeedNo)
    OUTPUT INSERTED.Id
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    try:
        cursor.execute(
            "SELECT Slot FROM storage_items WHERE ProdId = %s",
            (product['prodid'],),
        )
        if cursor.fetchone():
            return jsonify({"error": "Product already exists"}), 409

        cursor.execute(query, tuple(product[field] for field in required_fields))
        new_id = cursor.fetchone()[0]
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True, "id": new_id})


# DELETE /removestorageitem - Delete one storage item by its id.
@app.route('/removestorageitem', methods=['DELETE'])
def remove_storage_item():
    item_id = request.args.get('id', type=int)

    if not item_id:
        return jsonify({"error": "id parameter is required"}), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute("DELETE FROM storage_items WHERE Id = %s", (item_id,))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True})


# GET /modules - List every module.
@app.route('/modules', methods=['GET'])
def get_modules():
    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    cursor.execute(
        """
        SELECT ModuleId, ModuleCode, ModuleName, IsActive
        FROM Modules
        ORDER BY ModuleId
        """
    )
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    cursor.close()
    connection.close()
    return jsonify([dict(zip(columns, row)) for row in rows])


# POST /modules - Create a module (ModuleCode, ModuleName, IsActive).
@app.route('/modules', methods=['POST'])
def create_module():
    module = request.get_json(silent=True)
    if not isinstance(module, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    module_code = module.get('modulecode')
    module_name = module.get('modulename')
    is_active = module.get('isactive', True)
    if not module_code or not module_name:
        return jsonify({"error": "modulecode and modulename are required"}), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO Modules (ModuleCode, ModuleName, IsActive)
            OUTPUT INSERTED.ModuleId
            VALUES (%s, %s, %s)
            """,
            (module_code, module_name, is_active),
        )
        module_id = cursor.fetchone()[0]
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True, "moduleid": module_id}), 201


# PUT /modules/<module_id> - Update one or more fields of a module.
@app.route('/modules/<int:module_id>', methods=['PUT'])
def update_module(module_id):
    module = request.get_json(silent=True)
    if not isinstance(module, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    fields = []
    values = []
    for field, column in (
        ('modulecode', 'ModuleCode'),
        ('modulename', 'ModuleName'),
        ('isactive', 'IsActive'),
    ):
        if field in module:
            fields.append(f'{column} = %s')
            values.append(module[field])

    if not fields:
        return jsonify({"error": "At least one module field is required"}), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        values.append(module_id)
        cursor.execute(
            f"UPDATE Modules SET {', '.join(fields)} WHERE ModuleId = %s",
            tuple(values),
        )
        if cursor.rowcount == 0:
            connection.rollback()
            return jsonify({"error": "Module not found"}), 404
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True})


# GET /roles - List every role with the modules assigned to it.
@app.route('/roles', methods=['GET'])
def get_roles():
    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    cursor.execute(
        """
        SELECT r.RoleId, r.RoleName, r.Description,
               m.ModuleId, m.ModuleCode, m.ModuleName, m.IsActive
        FROM Roles r
        LEFT JOIN RoleModules rm ON rm.RoleId = r.RoleId
        LEFT JOIN Modules m ON m.ModuleId = rm.ModuleId
        ORDER BY r.RoleId, m.ModuleId
        """
    )
    rows = cursor.fetchall()
    roles = {}
    for role_id, role_name, description, module_id, module_code, module_name, is_active in rows:
        role = roles.setdefault(role_id, {
            "roleid": role_id,
            "rolename": role_name,
            "description": description,
            "modules": [],
        })
        if module_id is not None:
            role["modules"].append({
                "moduleid": module_id,
                "modulecode": module_code,
                "modulename": module_name,
                "isactive": is_active,
            })
    cursor.close()
    connection.close()
    return jsonify(list(roles.values()))


# POST /roles - Create a role (RoleName, Description).
@app.route('/roles', methods=['POST'])
def create_role():
    role = request.get_json(silent=True)
    if not isinstance(role, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    role_name = role.get('rolename')
    description = role.get('description')
    if not role_name:
        return jsonify({"error": "rolename is required"}), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO Roles (RoleName, Description)
            OUTPUT INSERTED.RoleId
            VALUES (%s, %s)
            """,
            (role_name, description),
        )
        role_id = cursor.fetchone()[0]
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True, "roleid": role_id}), 201


# PUT /roles/<role_id> - Update a role's name and/or description.
@app.route('/roles/<int:role_id>', methods=['PUT'])
def update_role(role_id):
    role = request.get_json(silent=True)
    if not isinstance(role, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    fields = []
    values = []
    for field, column in (('rolename', 'RoleName'), ('description', 'Description')):
        if field in role:
            fields.append(f'{column} = %s')
            values.append(role[field])
    if not fields:
        return jsonify({"error": "At least one role field is required"}), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        values.append(role_id)
        cursor.execute(
            f"UPDATE Roles SET {', '.join(fields)} WHERE RoleId = %s",
            tuple(values),
        )
        if cursor.rowcount == 0:
            connection.rollback()
            return jsonify({"error": "Role not found"}), 404
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True})


# POST /roles/<role_id>/modules - Assign a module to a role.
@app.route('/roles/<int:role_id>/modules', methods=['POST'])
def assign_module_to_role(role_id):
    assignment = request.get_json(silent=True)
    if not isinstance(assignment, dict) or not assignment.get('moduleid'):
        return jsonify({"error": "moduleid is required"}), 400

    module_id = assignment['moduleid']
    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute("SELECT RoleId FROM Roles WHERE RoleId = %s", (role_id,))
        if not cursor.fetchone():
            return jsonify({"error": "Role not found"}), 404
        cursor.execute("SELECT ModuleId FROM Modules WHERE ModuleId = %s", (module_id,))
        if not cursor.fetchone():
            return jsonify({"error": "Module not found"}), 404
        cursor.execute(
            "INSERT INTO RoleModules (RoleId, ModuleId) VALUES (%s, %s)",
            (role_id, module_id),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True}), 201


# DELETE /roles/<role_id>/modules/<module_id> - Unassign a module from a role.
@app.route('/roles/<int:role_id>/modules/<int:module_id>', methods=['DELETE'])
def remove_module_from_role(role_id, module_id):
    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute(
            "DELETE FROM RoleModules WHERE RoleId = %s AND ModuleId = %s",
            (role_id, module_id),
        )
        if cursor.rowcount == 0:
            connection.rollback()
            return jsonify({"error": "Role-module assignment not found"}), 404
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({"success": True})


# POST /register - Register a user in sgpdata.users (name optional, roleid defaults to 2).
@app.route('/register', methods=['POST'])
def register_user():
    user = request.get_json(silent=True)

    if not isinstance(user, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    phone_number = user.get('phonenumber')
    email = user.get('email')
    password = user.get('password')
    name = str(user.get('name') or '').strip()

    if not phone_number or not email or not password:
        return jsonify({
            "error": "phonenumber, email, and password are required",
        }), 400

    role_id = user.get('roleid')
    if role_id in (None, ''):
        role_id = 2

    if not ensure_handler_schema_ok():
        return jsonify({"error": "Database connection failed"}), 500

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT phonenumber FROM users WHERE phonenumber = %s",
            (phone_number,),
        )
        if cursor.fetchone():
            return jsonify({"error": "User already exists"}), 409

        cursor.execute(
            "SELECT RoleId FROM Roles WHERE RoleId = %s",
            (role_id,),
        )
        if not cursor.fetchone():
            return jsonify({"error": "Invalid roleid"}), 400

        cursor.execute(
            """
            INSERT INTO users (phonenumber, email, password, roleid)
            VALUES (%s, %s, %s, %s)
            """,
            (phone_number, email, password, role_id),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return jsonify({
        "success": True,
        "message": "User registered successfully",
    }), 201


# POST /authorize - Log a user in and return phonenumber, email, role and display name.
@app.route('/authorize', methods=['POST'])
def authorize_user():
    credentials = request.get_json(silent=True)

    if not isinstance(credentials, dict):
        return jsonify({"error": "JSON request body is required"}), 400

    phone_number = credentials.get('phonenumber')
    password = credentials.get('password')
    if not phone_number or not password:
        return jsonify({
            "error": "phonenumber and password are required",
        }), 400

    connection = connect_to_storage_database()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    if not ensure_handler_schema_ok():
        return jsonify({"error": "Database connection failed"}), 500

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            SELECT u.phonenumber, u.email, u.password, u.roleid, u.name, r.RoleName
            FROM users u
            LEFT JOIN Roles r ON r.RoleId = u.roleid
            WHERE u.phonenumber = %s
            """,
            (phone_number,),
        )
        row = cursor.fetchone()
    finally:
        cursor.close()
        connection.close()

    if not row or row[2] != password:
        return jsonify({"error": "Invalid phone number or password"}), 401

    return jsonify({
        "success": True,
        "user": {
            "phonenumber": row[0],
            "email": row[1],
            "roleid": row[3],
            "rolename": row[5],
            "name": _display_name(row[4], row[1], row[0]),
        },
    })


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
