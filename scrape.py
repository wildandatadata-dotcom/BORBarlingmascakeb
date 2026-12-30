import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

KABUPATEN = {
    "3302": "Banyumas",
    "3303": "Purbalingga",
    "3304": "Banjarnegara",
    "3301": "Cilacap",
    "3305": "Kebumen",
    "3329": "Brebes",
}

KELAS_LIST = ["VIP / VVIP", "Kelas 1", "Kelas 2", "Kelas 3", "Intensif", "Isolasi", "Lainnya"]
MAX_HISTORY = 90  # Simpan tren hingga 90 hari (3 bulan) terakhir

def klasifikasi_kelas(teks_ruang: str) -> str:
    teks = teks_ruang.upper()
    if any(k in teks for k in ["ICU", "NICU", "PICU", "HCU", "ICCU", "CVCU", "INTENSIF", "PERINA", "PERINATOLOGI"]):
        return "Intensif"
    if any(k in teks for k in ["ISOLASI", "ISO ", "TEKANAN NEGATIF"]):
        return "Isolasi"
    if any(k in teks for k in ["VVIP", "VIP", "SUITE", "PRESIDENT", "UTAMA", "EXECUTIVE", "EKSEKUTIF", "PAVILIUN"]):
        return "VIP / VVIP"
    if re.search(r"(KELAS|KLS|KL)\s*\.?\s*(III\b|3\b)", teks):
        return "Kelas 3"
    if re.search(r"(KELAS|KLS|KL)\s*\.?\s*(II\b|2\b)", teks):
        return "Kelas 2"
    if re.search(r"(KELAS|KLS|KL)\s*\.?\s*(I\b|1\b)", teks):
        return "Kelas 1"
    return "Lainnya"

def ambil_daftar_rs(kode_kab: str) -> dict:
    url = f"https://keslan.kemkes.go.id/app/siranap/rumah_sakit?jenis=2&propinsi=33prop&kabkota={kode_kab}"
    daftar_rs = {}
    try:
        resp = requests.get(url, headers=HEADERS, timeout=25, verify=False)
        if resp.status_code != 200:
            return daftar_rs
        soup = BeautifulSoup(resp.text, "html.parser")
        for link in soup.find_all("a", href=True):
            match_kode = re.search(r"kode_rs=([A-Za-z0-9]+)", link["href"])
            if match_kode:
                kode_rs = match_kode.group(1)
                if kode_rs in daftar_rs:
                    continue
                card = link.find_parent("div", class_="card")
                nama_rs = f"RS {kode_rs}"
                if card:
                    judul = card.find(["h5", "h6", "strong"])
                    if judul:
                        nama_rs = judul.get_text(" ", strip=True)
                daftar_rs[kode_rs] = nama_rs
    except Exception as e:
        print(f"Gagal ambil daftar RS kab {kode_kab}: {e}")
    return daftar_rs

def main():
    hasil_rs = []

    for kode_kab, nama_kab in KABUPATEN.items():
        print(f"Mengambil daftar RS: {nama_kab} ({kode_kab})...")
        daftar_rs = ambil_daftar_rs(kode_kab)
        for kode_rs, nama_rs in daftar_rs.items():
            url = (
                f"https://keslan.kemkes.go.id/app/siranap/tempat_tidur"
                f"?kode_rs={kode_rs}&jenis=2&propinsi=33prop&kabkota={kode_kab}"
            )
            try:
                resp = requests.get(url, headers=HEADERS, timeout=20, verify=False)
                if resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.text, "html.parser")

                per_kelas = {k: 0 for k in KELAS_LIST}
                total_tt = 0
                total_terisi = 0

                for card in soup.find_all("div", class_="card"):
                    teks_card = card.get_text(" ", strip=True)
                    if "Tempat Tidur" not in teks_card and "Kosong" not in teks_card:
                        continue

                    match_tt = re.search(r"Tempat Tidur\s*[:\-]?\s*(\d+)", teks_card, re.I)
                    match_kosong = re.search(r"Kosong\s*[:\-]?\s*(\d+)", teks_card, re.I)

                    if match_tt and match_kosong:
                        tt = int(match_tt.group(1))
                        kosong = int(match_kosong.group(1))
                        terisi = max(tt - kosong, 0)

                        kelas = klasifikasi_kelas(teks_card)
                        per_kelas[kelas] += terisi
                        total_tt += tt
                        total_terisi += terisi

                if total_tt > 0:
                    bor = round((total_terisi / total_tt) * 100, 1)
                    hasil_rs.append({
                        "kode_rs": kode_rs,
                        "nama_rs": nama_rs,
                        "kabupaten": nama_kab,
                        "total_tt": total_tt,
                        "total_terisi": total_terisi,
                        "bor": bor,
                        "per_kelas": per_kelas
                    })
                time.sleep(0.25)
            except Exception as e:
                print(f"Lewati {nama_rs}: {e}")

    if not hasil_rs:
        print("Tidak ada data valid. Data lama dipertahankan.")
        return

    wib = timezone(timedelta(hours=7))
    now = datetime.now(wib)
    updated_str = now.strftime("%d %b %Y, %H:%M WIB")
    today_str = now.strftime("%d/%m/%Y")  # 1 titik per hari

    # 1. Simpan data terbaru (data.json)
    output = {
        "updated_at": updated_str,
        "kabupaten_list": list(KABUPATEN.values()),
        "kelas_list": KELAS_LIST,
        "hospitals": sorted(hasil_rs, key=lambda x: x["total_terisi"], reverse=True)
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    # 2. Update arsip tren harian (history.json)
    history = []
    if os.path.exists("history.json"):
        try:
            with open("history.json", "r", encoding="utf-8") as f:
                history = json.load(f)
        except Exception:
            history = []

    # Bersihkan titik lama yang masih berformat jam (mengandung ':')
    history = [h for h in history if ":" not in h.get("t", "")]

    snapshot = {
        "t": today_str,
        "rs": {
            r["kode_rs"]: {
                "tot": r["total_terisi"],
                "k": r["per_kelas"]
            } for r in hasil_rs
        }
    }

    # Jika tanggal hari ini sudah ada, timpa dengan data terbaru. Jika belum, tambahkan baru.
    if history and history[-1].get("t") == today_str:
        history[-1] = snapshot
    else:
        history.append(snapshot)

    history = history[-MAX_HISTORY:]

    with open("history.json", "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False)

    print(f"Sukses update {len(hasil_rs)} RS di {len(KABUPATEN)} kabupaten. Total histori: {len(history)} hari.")

if __name__ == "__main__":
    main()
