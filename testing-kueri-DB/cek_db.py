import psycopg2

try:
    # Melakukan koneksi
    connection = psycopg2.connect(
        user="openbmp",
        password="openbmp",
        host="10.160.222.187",
        port="5432",
        database="openbmp"
    )

    cursor = connection.cursor()
    
    # Menjalankan query yang Anda minta
    query = """
    SELECT peer_hash_id, state, "timestamp"
    FROM peer_event_log
    ORDER BY "timestamp" DESC
    LIMIT 5;
    """
    
    cursor.execute(query)
    records = cursor.fetchall()
    
    print("--- Koneksi Berhasil! Ini 5 data terbaru ---")
    for row in records:
        print(f"ID: {row[0]} | State: {row[1]} | Time: {row[2]}")

except Exception as error:
    print("Error saat koneksi ke PostgreSQL:", error)

finally:
    if 'connection' in locals() and connection:
        cursor.close()
        connection.close()
