"""功能清單。要加新功能：寫一個 features\\xxx.py（照 coffee.py 的樣子），再加進 READY。"""
from .auto import Auto
from .coffee import Coffee
from .daily import Daily
from .dodge import Dodge
from .scarlet import Scarlet

READY = [("自動化", Auto), ("自動化", Coffee), ("自動化", Daily), ("自動化", Scarlet), ("戰鬥輔助", Dodge)]
# 還沒做好的：只顯示灰色名稱，不能點，也不會執行。(圖示, 名稱)
# 預設收在「開發中」。做好後搬到 READY 時注意：改過分類的使用者，那個功能會留在他收起來的「開發中」裡，要想辦法讓他看到。
COMING = [("\uE707", "導航"), ("\uE7FC", "自動歷練"), ("\uE7C1", "皇家騎術競技")]
