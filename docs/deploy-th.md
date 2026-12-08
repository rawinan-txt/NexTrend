# ทำให้ NexTrend อัปเดตเองอัตโนมัติ และเปิดเป็นเว็บออนไลน์

มี 2 ทาง ใช้คู่กันได้ ข้อมูลไปรวมที่ `data/published/` ที่เดียวกัน

| | ทางหลัก: GitHub Actions + Streamlit Cloud | ทางสำรอง: คอมที่บ้าน (Task Scheduler) |
|---|---|---|
| ใครดึง | GitHub ดึงให้ทุกวัน 08:23 น. | คอมคุณดึงทุกวันจันทร์ 09:17 น. |
| ต้องเปิดคอมไหม | ไม่ต้อง | ต้อง (ถ้าปิดอยู่ จะรันตอนเปิดเครื่องครั้งถัดไป) |
| โดน Google จำกัด (429) | บ่อยกว่า | น้อย |
| ได้เว็บออนไลน์ | ได้ ลิงก์ `*.streamlit.app` | ได้ ถ้าตั้งให้ push ขึ้น GitHub |

## ทางหลัก

### 1. GitHub Actions (ดึงข้อมูลทุกวัน)
ไฟล์ `.github/workflows/fetch-trends.yml` อยู่ใน repo แล้ว ไม่ต้องตั้งอะไรเพิ่ม

- ลองรันทันที: GitHub → แท็บ **Actions** → **Fetch Google Trends basket** → **Run workflow**
- แต่ละรอบดึงสูงสุด 12 ชุด (ราว 48 คำ) ประมาณ 4–5 วันจะครบทุกคำ จากนั้นจะวนอัปเดตทุกสัปดาห์
- ถ้า Google ตอบ 429 รอบนั้นจะเก็บเท่าที่ได้ แล้วพรุ่งนี้ทำต่อ (ไม่ถือว่าพัง)
- ถ้าขึ้น error เรื่อง permission ตอน push: Settings → Actions → General → Workflow permissions → เลือก **Read and write permissions**

### 2. Streamlit Community Cloud (เว็บออนไลน์)
1. เข้า https://share.streamlit.io แล้ว sign in ด้วย GitHub
2. **Create app** → เลือก repo `rawinan-txt/NexTrend`, branch `main`
3. Main file path: `src/nextrend/dashboard/app.py`
4. **Advanced settings** → Python version **3.12**
5. กด **Deploy** (ครั้งแรกใช้เวลาไม่กี่นาที)

เว็บอ่านข้อมูลจาก `data/published/*.csv` ทุกครั้งที่ GitHub Actions push ข้อมูลใหม่ Streamlit จะอัปเดตเว็บให้เอง
ถ้าไฟล์ยังไม่มี หน้าแรกจะขึ้นว่า "ยังไม่มีข้อมูลอันดับ" ให้รอ Actions รันก่อน

## ทางสำรอง: คอมที่บ้าน
เปิด PowerShell ในโฟลเดอร์โปรเจกต์ (หรือ Terminal ใน VS Code) แล้วรัน:

```powershell
# ลองดึงด้วยมือ 1 ครั้ง (ไม่ push)
.\scripts\fetch_and_publish.ps1

# ดึงแล้ว push ขึ้น GitHub ด้วย (เว็บออนไลน์จะอัปเดตตาม)
.\scripts\fetch_and_publish.ps1 -Push

# ตั้งเวลาให้ Windows รันเองทุกวันจันทร์ 09:17
.\scripts\register_weekly_task.ps1
```

- ถ้า PowerShell ไม่ยอมรันสคริปต์ ให้รันก่อนครั้งเดียว: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
- ดูผลย้อนหลังได้ที่ `data/fetch-log.txt`
- ยกเลิกการตั้งเวลา: `Unregister-ScheduledTask -TaskName "NexTrend weekly fetch" -Confirm:$false`

## ดึงเองด้วยมือ (แบบเดิม) ยังทำได้เสมอ
```bash
uv run nextrend basket fetch          # ดึง
uv run nextrend basket publish        # อัปเดตไฟล์ data/published (ถ้าจะ push ขึ้นเว็บ)
uv run nextrend basket load-published # ดึงข้อมูลที่ GitHub เก็บไว้มาใส่ฐานข้อมูลในเครื่อง
```
