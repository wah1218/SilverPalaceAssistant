# Silver Palace Assistant

《白銀之城》的電腦版輔助工具：咖啡工坊、紅藤秘弈、每日領獎、輔助閃避，和把前三項一次跑完的一鍵自動化。

**只是想用的人，請到 Releases 下載 zip，不用看這一頁的安裝步驟。** 解壓縮後看裡面的 `使用說明.txt`。

- 不是官方工具。它會代替你按鍵盤和滑鼠，可能違反遊戲規定，帳號有被封鎖的風險，請自己決定要不要用。
- 隨時按 F12 停止。
- 遊戲要用繁體中文、16:9。

## 從原始碼執行

需要 Windows 10／11（64 位元）和 Python 3.14。

```powershell
python -m pip install -r requirements.txt
```

用系統管理員身分打開 PowerShell，再執行：

```powershell
python assistant\sp_main.py
```

## 資料夾

| 資料夾 | 內容 |
|---|---|
| `assistant` | 介面和一鍵自動化 |
| `coffee`、`daily`、`dodge`、`scarlet` | 各功能 |
| `silver_palace` | 共用的視窗和按鍵 |
| `launcher` | `Silver Palace Assistant.exe` 的原始碼 |

用過之後會產生設定和紀錄（`.gitignore` 已經排除），裡面可能有你的 API Key，不要上傳。

用到的其他軟體見 `授權清單.md`。
