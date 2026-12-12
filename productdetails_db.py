import pymssql
import os
from datetime import date, datetime


def _iso(value):
    """Renders a SQL date/datetime as an ISO string, leaving other values be."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def connect_to_database():
    try:
        connection = pymssql.connect(
            server=os.environ.get("DB_SERVER", "49.207.15.41"),
            port=int(os.environ.get("DB_PORT", "9880")),
            user=os.environ.get("DB_USER", "userpm"),
            password=os.environ.get("DB_PASSWORD", "Dst@9880**"),
            database=os.environ.get("DB_NAME", "Data2627"),
        )
        return connection
    except Exception as e:
        print("Error while connecting to database:", e)
        return None


def connect_to_storage_database():
    try:
        connection = pymssql.connect(
           server=os.environ.get("DB_SERVER", "49.207.15.41"),
            port=int(os.environ.get("DB_PORT", "9880")),
            user=os.environ.get("DB_USER", "userpm"),
            password=os.environ.get("DB_PASSWORD", "Dst@9880**"),
            database=os.environ.get("STORAGE_DB_NAME", "sgpdata"),
        )
        return connection
    except Exception as e:
        print("Error while connecting to storage database:", e)
        return None

# def connect_to_database():
#     try:
#         connection = pymssql.connect(
#             server=os.environ.get("DB_SERVER", "HOME-GAMBO"),
#             port=int(os.environ.get("DB_PORT", "1433")),
#             user=os.environ.get("DB_USER", "kishan2"),
#             password=os.environ.get("DB_PASSWORD", "kishan"),
#             database=os.environ.get("DB_NAME", "Data2627"),
#         )
#         return connection
#     except Exception as e:
#         print("Error while connecting to database:", e)
#         return None


# def connect_to_storage_database():
#     try:
#         connection = pymssql.connect(
#            server=os.environ.get("DB_SERVER", "HOME-GAMBO"),
#             port=int(os.environ.get("DB_PORT", "1433")),
#             user=os.environ.get("DB_USER", "kishan2"),
#             password=os.environ.get("DB_PASSWORD", "kishan"),
#             database=os.environ.get("STORAGE_DB_NAME", "sgpdata"),
#         )
#         return connection
#     except Exception as e:
#         print("Error while connecting to storage database:", e)
#         return None


def fetch_data(product_name):
    connection = connect_to_database()
    if not connection:
        return []

    cursor = connection.cursor()
    query = "SELECT Name, Mrp,Excomment,RackNo,RndId FROM Product WHERE Name LIKE %s"
    cursor.execute(query, (product_name + '%',))

    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [dict(zip(columns, row)) for row in rows]

    cursor.close()
    connection.close()
    return data


def search_products(query, limit=25):
    """Products matching a code or a name, for the manual add-to-storage screen.

    An all-digit query is treated as a barcode or RndId lookup so scanning a
    code resolves to exactly one product. Anything else is a case-insensitive
    contains-search across Code, Name and the company short name.
    """
    connection = connect_to_database()
    if not connection:
        return []

    cursor = connection.cursor()
    query = query.strip()
    columns = """
        p.RndId, p.Code, p.Name, p.Packing, p.Mrp, p.RackNo,
        p.ComId, p.ComShName, c.Name AS CompanyName
    """

    if query.isdigit():
        sql = f"""
        SELECT TOP ({limit}) {columns}
        FROM Product p
        LEFT JOIN Company c ON c.RndId = p.ComId
        WHERE p.RndId = %s OR p.Code = %s OR p.UniCode = %s
        ORDER BY p.Name
        """
        cursor.execute(sql, (int(query), query, query))
    else:
        pattern = f"%{query}%"
        sql = f"""
        SELECT TOP ({limit}) {columns}
        FROM Product p
        LEFT JOIN Company c ON c.RndId = p.ComId
        WHERE p.Code LIKE %s OR p.Name LIKE %s OR p.ComShName LIKE %s
        ORDER BY p.Name
        """
        cursor.execute(sql, (pattern, pattern, pattern))

    rows = cursor.fetchall()
    columns_out = [column[0] for column in cursor.description]
    data = [dict(zip(columns_out, row)) for row in rows]

    cursor.close()
    connection.close()
    return data


def fetch_first_batch_for_product(prod_id):
    """The batch to store for a product: earliest expiry with stock on hand.

    storage_items.BatchId is NOT NULL, so a batch must always be resolved. FEFO
    (first-expiry-first-out) keeps the soonest-to-expire stock visible.
    """
    connection = connect_to_database()
    if not connection:
        return None

    cursor = connection.cursor()
    query = """
    SELECT TOP 1 RndId, BatchNo, Qty, Packing, Mrp, PurFeedNo,
           ExpMonth, ExpYear, PurDate
    FROM Batch
    WHERE ProdId = %s AND ISNULL(Qty,0) > 0
    ORDER BY ExpYear ASC, ExpMonth ASC, PurDate DESC
    """
    cursor.execute(query, (prod_id,))
    row = cursor.fetchone()
    columns = [column[0] for column in cursor.description]
    data = dict(zip(columns, row)) if row else None

    cursor.close()
    connection.close()
    return data


def product_already_stored(prod_id):
    """The slot a product already occupies in storage, or None if it is free."""
    connection = connect_to_storage_database()
    if not connection:
        return None

    cursor = connection.cursor()
    cursor.execute(
        "SELECT TOP 1 Slot FROM storage_items WHERE ProdId = %s",
        (prod_id,),
    )
    row = cursor.fetchone()

    cursor.close()
    connection.close()
    return row[0] if row else None


def fetch_all_products():
    connection = connect_to_database()
    if not connection:
        return []

    cursor = connection.cursor()
    query = "SELECT RndId, Name FROM Product ORDER BY RndId"
    cursor.execute(query)

    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [dict(zip(columns, row)) for row in rows]

    cursor.close()
    connection.close()
    return data


def ensure_handler_schema():
    """Brings the storage database up to the invoice-handler schema.

    Adds the display name to `users` and creates the table that tracks which
    user is currently working on an invoice. Both steps are idempotent, so this
    is safe to call on every start up. Returns the list of changes applied.
    """
    connection = connect_to_storage_database()
    if not connection:
        return None

    applied = []
    cursor = connection.cursor()
    try:
        cursor.execute(
            "IF COL_LENGTH('users', 'name') IS NULL "
            "ALTER TABLE users ADD name NVARCHAR(100) NULL"
        )
        if cursor.rowcount:
            applied.append("users.name")

        cursor.execute(
            """
            IF OBJECT_ID('invoice_handlers', 'U') IS NULL
            CREATE TABLE invoice_handlers (
                phonenumber VARCHAR(20) NOT NULL PRIMARY KEY,
                username NVARCHAR(100) NULL,
                feedno NVARCHAR(50) NOT NULL,
                claimedat DATETIME NOT NULL DEFAULT GETDATE()
            )
            """
        )
        if cursor.rowcount:
            applied.append("invoice_handlers")

        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return applied


def claim_invoice(phonenumber, feedno, username):
    """Points the user at an invoice, releasing whatever they held before.

    The primary key is the phone number, so a user can only ever hold one
    invoice: claiming a new one overwrites the old claim instead of leaving a
    stale name behind.
    """
    connection = connect_to_storage_database()
    if not connection:
        return None

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            MERGE invoice_handlers AS target
            USING (SELECT %s AS phonenumber) AS src
                ON target.phonenumber = src.phonenumber
            WHEN MATCHED THEN
                UPDATE SET username = %s, feedno = %s, claimedat = GETDATE()
            WHEN NOT MATCHED THEN
                INSERT (phonenumber, username, feedno, claimedat)
                VALUES (%s, %s, %s, GETDATE());
            """,
            (phonenumber, username, feedno, phonenumber, username, feedno),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return fetch_invoice_handler(feedno)


def release_invoice(phonenumber, feedno=None):
    """Drops the user's claim so the invoice shows as unhandled again.

    Passing `feedno` only releases the claim when it is still the one the user
    holds, so a stale release from a screen that was already replaced cannot
    clear a newer claim.
    """
    connection = connect_to_storage_database()
    if not connection:
        return None

    cursor = connection.cursor()
    try:
        if feedno:
            cursor.execute(
                "DELETE FROM invoice_handlers "
                "WHERE phonenumber = %s AND LOWER(feedno) = LOWER(%s)",
                (phonenumber, feedno),
            )
        else:
            cursor.execute(
                "DELETE FROM invoice_handlers WHERE phonenumber = %s",
                (phonenumber,),
            )
        released = cursor.rowcount
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()

    return released


def fetch_invoice_handler(feedno):
    """The user currently handling an invoice, or None when nobody holds it."""
    connection = connect_to_storage_database()
    if not connection:
        return None

    cursor = connection.cursor()
    cursor.execute(
        """
        SELECT phonenumber, username, feedno, claimedat
        FROM invoice_handlers
        WHERE LOWER(feedno) = LOWER(%s)
        """,
        (feedno,),
    )
    row = cursor.fetchone()
    columns = [column[0] for column in cursor.description]
    handler = dict(zip(columns, row)) if row else None

    cursor.close()
    connection.close()

    if handler:
        handler['claimedat'] = _iso(handler['claimedat'])
    return handler


def fetch_invoice_handlers():
    """Every invoice that currently has a user working on it."""
    connection = connect_to_storage_database()
    if not connection:
        return []

    cursor = connection.cursor()
    cursor.execute(
        "SELECT phonenumber, username, feedno, claimedat FROM invoice_handlers"
    )
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    data = [dict(zip(columns, row)) for row in rows]

    cursor.close()
    connection.close()

    for row in data:
        row['claimedat'] = _iso(row['claimedat'])
    return data


def _select_batches(cursor):
    """Reads the current batch cursor set into a list of dicts."""
    rows = cursor.fetchall()
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in rows]


def fetch_batches_by_invoice(invoice):
    """Batches purchased on the given feed number, newest purchase first."""
    connection = connect_to_database()
    if not connection:
        return []

    cursor = connection.cursor()
    query = """
    SELECT
        b.RndId, b.ProdId, b.batchno, b.Margin, b.Mrp, b.PurFeedNo, b.Purdate,
        b.RetMargin, b.BillPrice, b.PurDis, p.Name AS pname
    FROM Batch b
    LEFT JOIN Product p ON p.RndId = b.ProdId
    WHERE LOWER(b.PurFeedNo) = LOWER(%s)
    ORDER BY b.Purdate DESC
    """
    cursor.execute(query, (invoice,))

    data = _select_batches(cursor)

    cursor.close()
    connection.close()
    return data


def fetch_batches_by_products(prod_ids):
    """Every batch of the given products, newest purchase first."""
    if not prod_ids:
        return []

    connection = connect_to_database()
    if not connection:
        return []

    placeholders = ', '.join(['%s'] * len(prod_ids))
    cursor = connection.cursor()
    query = f"""
    SELECT
        b.RndId, b.ProdId, b.batchno, b.Margin, b.Mrp, b.PurFeedNo, b.Purdate,
        b.RetMargin, b.BillPrice, b.PurDis, p.Name AS pname
    FROM Batch b
    LEFT JOIN Product p ON p.RndId = b.ProdId
    WHERE b.ProdId IN ({placeholders})
    ORDER BY b.Purdate DESC
    """
    cursor.execute(query, tuple(prod_ids))

    data = _select_batches(cursor)

    cursor.close()
    connection.close()
    return data
