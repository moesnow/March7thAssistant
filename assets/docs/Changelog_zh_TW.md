# 更新日誌

> 本文件由簡體中文版經 OpenCC 簡繁轉換產生，用語以台灣習慣為準；內容如有差異，請以簡體中文版為準。

## v2026.12.10

使用 **v2026.12.5 ～ v2026.12.7** 且提示「更新被阻塞」的使用者，請參閱 [舊版本升級處理辦法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。

***

開拓者開拓者！這次本姑娘又帶來了一個超級實用的新本領！✨

還記得以前遇到問題，大家只能截圖、找日誌，再想辦法發給本姑娘嗎？現在電腦版也新增 「上報問題」 啦！無論是在總覽、執行記錄還是幫助頁面，都能一鍵提交脫敏日誌和出錯畫面！這樣本姑娘就能更快找到搗亂的 Bug 了，終於不用隔著螢幕猜謎啦！

除此之外，歷戰餘響頁面現在可以直接選擇副本，桌面分身也新增了切換視窗和顯示桌面的操作。macOS 的開拓者也有好訊息，ADB 現在可以自動查詢，還能一鍵下載安裝！

當然，最近大家反饋的各種小麻煩也都在持續收拾中。呼～本姑娘的工具箱又升級啦！快來試試新版本吧！📸💕

- 電腦版新增「上報問題」，可從執行記錄、總覽和幫助頁提交脫敏日誌與出錯畫面，命令列支援 `--report` 上報
- 歷戰餘響頁新增副本選擇，總覽同步顯示所選副本
- 桌面分身新增「切換視窗」和「顯示桌面」操作
- macOS 支援自動查詢 ADB，並可一鍵下載安裝 [#1571](https://github.com/moesnow/March7thAssistant/pull/1571) @ruizhengu
- 改進排查包匯出，補全桌面分身錯誤、最近失敗記錄和出錯畫面，後臺打包並加強隱私遮擋 [#1551](https://github.com/moesnow/March7thAssistant/pull/1551) @Oc8369
- 修復安卓版國際服首次啟動時無法識別「開始遊戲」頁面的問題
- 改進安卓和電腦版 ADB 模式的啟動恢復，自動處理部分登入網路異常提示，修復雲遊戲大廳排版異常和部分應用分身啟動卡住的問題
- 改進安卓遊戲退出、後臺凍結和畫面縮放異常的識別與提示，減少誤報和長時間等待
- 改進安卓 Shizuku 中途停止和連線斷開的處理，補充 Android 17 相容性提示，減少回包延遲導致的誤斷連
- 改進觸屏副本查詢、列表滾動和補充開拓力後的返回流程，減少慢識別或短暫取圖失敗導致的中斷
- 修復觸屏戰後光錐展示頁卡住，以及「反造物主」教學被誤判為戰敗的問題
- 改進每日實訓和週期獎勵領取，減少領獎時卡住或誤判失敗的問題
- 修復支援禮盒因介面縮放漏識別，以及「支援獎勵」到賬面板無法正常確認的問題 [#1565](https://github.com/moesnow/March7thAssistant/pull/1565) @karegyudon
- 執行記錄補充單項重試未執行的具體原因 [#1566](https://github.com/moesnow/March7thAssistant/pull/1566) @23swccp
- 修復幫助頁部分官網文件連結無法點選的問題
- 修復安卓版首頁任務進度條移出頂部卡片的佈局問題
- 修復電腦版和安卓版「長夜」主題普通提示圖示的配色問題 [#1573](https://github.com/moesnow/March7thAssistant/pull/1573) @Oc8369
- 修正 Mirror醬 更新源提示中的設定路徑 [#1558](https://github.com/moesnow/March7thAssistant/pull/1558) @2436238575
- 最佳化效能和穩定性並修復若干已知問題
- [歡迎關注我們的B站賬號，獲取最新動態和教程](https://space.bilibili.com/3706960664857075)

## v2026.12.9

### 舊版本無法自動更新？別擔心，可以無損升級！

開拓者們，注意啦！如果你目前使用的是 **v2026.12.5、v2026.12.6 或 v2026.12.7**，自動更新到 v2026.12.8 及之後的版本時，可能會遇到「更新被阻塞」的提示。點選重試或重啟電腦後再次更新也無法解決。

這是舊版本更新程式的相容性問題，給大家添麻煩啦！🥺

**根據當前版本，選擇對應的處理方式：**

- **v2026.12.4 及更早版本：** 不受此次問題影響，可以正常自動更新。
- **v2026.12.5 ～ v2026.12.7：** 請按照下面的方法手動升級。

**方法一：直接啟動更新程式（推薦）**

適用於安裝路徑不超過 260 個字元的情況，無需重新下載更新包，也不會影響已有設定和資料。

1. 在更新阻塞提示中點選「取消」。
2. 開啟三月七小助手的安裝目錄。
3. 找到並雙擊 `March7th Updater.exe`。
4. 等待更新程式完成升級即可！

如果之前已經通過小助手下載過更新包，更新程式會自動複用已有檔案，不需要重新下載哦！

**方法二：手動覆蓋安裝**

如果方法一無法使用，也可以：

1. 下載最新版完整壓縮包。
2. 將壓縮包解壓到三月七小助手原來的安裝目錄。
3. 選擇覆蓋已有檔案，等待解壓完成即可。

**注意：不要刪除原安裝目錄中的 `userdata` 資料夾！** 裡面儲存著你的配置和資料，保留它們就能繼續使用原來的設定。

**額外注意事項**

如果你在 v2026.12.5 ～ v2026.12.7 期間使用過「開機自啟」或「免 UAC 執行」功能，舊版可能留下了失效的啟動路徑。

升級完成後，到對應設定中重新切換一次開關即可。

好啦！不用解除安裝，也不用清空配置，更不需要從頭折騰一遍！感謝大家的理解與耐心，本姑娘會繼續把更新流程照顧好的！💕

- 修復更新器在 Windows 擴充套件路徑下誤判自身被佔用，以及深層目錄下下載和校驗失敗的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.12.8

開拓者們！最近是不是覺得本姑娘更新得有點勤呀？🤣

嘿嘿，最近一直在忙著修修補補、完善各種細節，每次發現新的問題，都想趕緊解決了帶給大家。如果版本更新得有點頻繁，還請大家多多包涵啦！也謝謝一直以來願意反饋問題、幫助測試的開拓者們！💕

這次還有一個好訊息！安卓版終於支援國際服啦！ 兌換碼和已使用記錄也會按國服、國際服分別管理，不用擔心兩邊的記錄混在一起了！

另外，躍遷記錄匯入、KOOK 私聊推送、貨幣戰爭和不可知域的自動化也都有不少改進，連一些容易卡住的小細節都被本姑娘抓出來修理啦！

好啦，新的改進又打包完成！感謝大家一直陪著小助手一起成長，咱們下次更新再見啦！📸✨

- 安卓版和電腦版 ADB 模式新增國際服支援，兌換碼和已使用記錄按國服、國際服分別管理 [#1545](https://github.com/moesnow/March7thAssistant/pull/1545) @hayden20120102-collab
- 改進躍遷記錄匯入與合併的相容性，減少因時間、語言、時區等資訊缺失或格式不同而拒絕匯入的問題
- 修復躍遷記錄更新誤讀過期快取或其他頁面憑據，導致獲取記錄失敗的問題
- 改進 Windows 路徑處理，修復部分安裝目錄下更新後無法啟動的問題
- 修復 KOOK 私聊通知介面與訊息型別錯誤，恢復私聊文字和圖片推送 [#1541](https://github.com/moesnow/March7thAssistant/pull/1541) @moranfanhua
- 改進劇情跳過和簡訊回覆按鈕識別，減少自動操作卡住的問題
- 改進餘燼兌換的數量調整與重試，減少點選未生效導致少兌的問題
- 改進飾品提取首領場地識別，減少已入場卻等待超時的問題
- 修復貨幣戰爭「圖鑑優先」誤過濾正常投資策略，以及 A820 遇到未評分投資卡時無法繼續選卡的問題
- 改進「不可知域」和貨幣戰爭的普通啟動與中途接管判定，避免月卡等彈窗干擾，並減少恢復過程中的誤報與重複日誌
- 修復「不可知域」通關後因切頁等待不足而反覆開關選單的問題
- 統一電腦版和安卓版「長夜」主題的強調色，最佳化周常進度與更新入口配色 [#1547](https://github.com/moesnow/March7thAssistant/pull/1547) @Oc8369
- 修復 Windows 主視窗失焦時背景變色、原生陰影變淡的問題 [#1548](https://github.com/moesnow/March7thAssistant/pull/1548) @Oc8369
- 修復電腦版淺色主題下重複執行角標的配色問題 [#1550](https://github.com/moesnow/March7thAssistant/pull/1550) @Oc8369
- 最佳化效能和穩定性並修復若干已知問題

## v2026.12.7

開拓者！等等，本姑娘剛剛不是才釋出完新版本嗎？！怎麼又有新的麻煩找上門啦！😭

嗚嗚……看來這次還得再回來加個班！「不可知域」裡替換權杖時遇到的卡住問題終於修好啦，Windows 通知也調整了一下，不會再讓通知傳送失敗蓋住真正的遊戲錯誤了！

好啦好啦，這次是真的修完啦！本姑娘保證……至少先讓本姑娘喘口氣嘛！🥺💦

- 修復「不可知域」替換權杖時因同名或鎖定槽位而超時，以及異常重開卡住的問題
- Windows 系統通知傳送失敗時改為警告，保留具體原因，避免掩蓋原始遊戲錯誤
- 最佳化效能和穩定性並修復若干已知問題

## v2026.12.6

開拓者開拓者！最近本姑娘又去「不可知域」冒險啦！結果發現裡面還有不少小麻煩需要收拾！😭

有時候資訊欄擋住視線，有時候切換隊伍突然冒出命途確認彈窗，還有隊伍明明已經準備好了，卻因為識別問題遲遲出發不了……哼，這次本姑娘可把這些搗亂的傢伙好好教訓了一頓！另外，遇到還沒解鎖的區域，也會告訴你前置條件和該怎麼手動處理啦！

除此之外，推送渠道又多了一位新夥伴，介面主題也變得更清楚好看了！

呼～這次的冒險總算順利一些啦！開拓者，下次可要帶著本姑娘一起走得更遠哦！📸💕

- 「不可知域」未解鎖「誰人的陵寢」時，明確提示前置條件和手動處理方法
- 「不可知域」區域內會自動收起展開的左上角資訊欄，避免遮擋場景識別
- 新增 Server醬 Max 推送支援，可直接使用 `scx-` 開頭的 SendKey [#1538](https://github.com/moesnow/March7thAssistant/pull/1538) @easychen
- 統一電腦版、安卓版與官網的淺色主題強調色，加深細字、連結和圖示，提高辨識度
- 改進主題切換、任務狀態標籤和首頁立繪定位，修復 Windows 主題切換時短暫變色及雙端立繪水平偏移的問題 [#1534](https://github.com/moesnow/March7thAssistant/pull/1534) @Oc8369
- 修復電腦版側欄開合時視窗異常變高的問題，設定分類列表支援滾動
- 改進每日實訓卡片列表定位，偶發失敗時自動重試，減少任務中斷 [#1531](https://github.com/moesnow/March7thAssistant/pull/1531) @23swccp
- 改進「不可知域」與電腦版飾品提取的空隊伍識別和選隊恢復，第一支預設編隊改名後仍可自動選用
- 修復「不可知域」下載預設隊伍時，因切換命途確認彈窗而中斷的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.12.5

開拓者～～～本姑娘今天幾乎都在手機裡冒險啦！😭

不同手機的脾氣可真不一樣！有的啟動慢吞吞，有的後臺偷偷睡著，還有的許可權設定藏得特別深……為了讓大家遇到問題時少走彎路，本姑娘這次補充了好多啟動提示、許可權排查指引和執行診斷資訊！連雲遊戲懸浮球擋住按鈕這種小麻煩，也能主動提醒啦！

除此之外，後臺保活、息屏喚醒、虛擬屏恢復和觸屏操作也都進行了改進，希望以後能少遇到一些莫名其妙的中斷！

電腦版也沒閒著，修好了深層目錄更新時的一些問題，還調整了立繪和主題顯示。

呼……今天的冒險報告終於寫完啦！希望下次開拓者來找本姑娘的時候，是來分享好訊息，而不是又帶著一堆 Bug 來找我呀！🥺💕

- 安卓版新增遊戲慢啟動和啟動點按無響應提示，補充榮耀「智慧解析度」及 OPPO / 一加 / 真我「禁止許可權監控」的排查引導
- 安卓版新增雲遊戲懸浮球誤觸檢測，提示將懸浮球移到不遮擋遊戲按鈕的位置
- 完善安卓版遊戲退出、服務斷連和後臺省電限制的提示，設定頁顯示當前系統電池最佳化狀態
- 安卓版報錯時優先儲存新的整屏畫面，使用快取畫面時標註截圖和出錯時間，並補充執行診斷資訊
- 改進安卓版息屏自動喚醒、後臺保活和虛擬屏恢復，減少凍結後誤報斷連及部分機型無法啟動的問題
- 加快安卓版兌換碼獲取，改進觸屏兌換提交、獎勵領取和彈窗關閉的重試
- 改進雲遊戲排隊重試，減少成功進入排隊後因沿用舊重試次數而提前中斷的問題
- 改進觸屏介面導航及清體力結束後的返回流程，減少紅點干擾或轉場較慢造成的中斷
- 修復飾品提取空隊伍或自定義隊名導致任務中斷的問題
- 修復觸屏模式自動戰鬥和二倍速狀態識別異常的問題
- 副本戰鬥最長等待時間延長至 60 分鐘，觸屏退出副本最長等待時間延長至 60 秒
- 修復 Windows 深層目錄下更新檔案覆蓋遺漏、清理失敗及解壓日誌較多時卡住的問題 [#1523](https://github.com/moesnow/March7thAssistant/pull/1523) @angel12538
- 修復貨幣戰爭「本局奇遇」的繼續提示被遮擋時無法推進的問題 [#1526](https://github.com/moesnow/March7thAssistant/pull/1526) @23swccp
- 改進電腦版和安卓版首頁立繪的高度與底部對齊，統一長夜主題普通提示的配色 [#1522](https://github.com/moesnow/March7thAssistant/pull/1522) @Oc8369
- 最佳化效能和穩定性並修復若干已知問題

## v2026.12.4

開拓者開拓者！安卓版這次又解鎖新地圖啦！✨

現在不僅支援雲遊戲，還能使用 B 服客戶端啦！不同平臺的開拓者終於都能一起享受小助手的幫助了！

還有一個特別重要的新功能！**「上報問題」**終於登場啦！以前遇到問題，大家經常只發一張日誌截圖，本姑娘想幫忙排查都不知道從哪裡下手。現在只要一鍵上報，就能把本輪執行的錯誤日誌、裝置和系統資訊等排查資料一起送過來，必要的截圖也會先在本地處理 UID，再提交給我們，還能拿到專屬報告編號！

這樣一來，開拓者反饋問題更方便，本姑娘也能更快找到搗亂的 Bug 了！嘿嘿，這次總算不用隔著螢幕猜謎啦！📸💕

- 安卓版新增雲遊戲和 B 服客戶端支援
- 安卓版新增「上報問題」，可一鍵上傳本輪錯誤相關資訊，獲取報告編號
- 安卓版新增長夜月彩蛋 [#1511](https://github.com/moesnow/March7thAssistant/pull/1511) @Oc8369
- 安卓版遊戲預覽改用原圖，提高畫面清晰度
- 改進電腦版「完整執行」清單的狀態對齊與重複執行標記 [#1521](https://github.com/moesnow/March7thAssistant/pull/1521) @Oc8369
- 修復「不可知域」暫離後無法恢復、結算確認失敗的問題
- 修復「歡鬧廚房」火爆教學彈窗識別超時的問題 [#1515](https://github.com/moesnow/March7thAssistant/pull/1515) @tt-P607
- 完善「歡鬧廚房」啟動前的遊戲與解析度檢查
- 改進安卓遊戲靜音的相容性，修復任務結束時恢復遊戲聲音異常的問題
- 改進 Windows 系統通知，傳送失敗時提示通知開關、許可權等具體原因
- 修復 Windows 啟動時控制台黑框閃現，以及啟動後快速退出可能崩潰的問題
- 修復部分立繪中的三月七、長夜月顯示過矮的問題 [#1512](https://github.com/moesnow/March7thAssistant/pull/1512) @Oc8369
- 修復電腦版總覽切換執行結果時頁面自動下滾的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.12.2

開拓者開拓者！這次本姑娘又接到了好幾份新委託！✨

首先，**「專項任務」**終於登場啦！模擬宇宙的「不可知域」新增自動化支援，分形檔案和庸眾集都能幫你處理，還可以中途接管哦！另外，最近的「歡鬧廚房」活動也能自動推進劇情、升級店鋪和營業啦！

貨幣戰爭這邊也有新驚喜！新增了適用於 A8–20 的「那刻夏（A820）」策略，還能選擇讀取遊戲內推薦攻略，讓配隊更靈活！

除此之外，完整執行的任務安排也更自由了，還有不少操作體驗和戰鬥識別方面的改進。

嘿嘿，這次是不是又能幫開拓者省下不少時間啦？快來看看新版本吧！📸💕

- 新增「專項任務」頁，支援模擬宇宙「不可知域」的分形檔案和庸眾集自動化，可中途接管
- 新增「歡鬧廚房」活動自動化，支援劇情推進、店鋪升級和自動營業 [#1500](https://github.com/moesnow/March7thAssistant/pull/1500) @sj817
- 電腦版「完整執行」支援按組調整執行順序，按賬號方案儲存，必要時在最後補領每日實訓和無名勳禮獎勵
- 新增貨幣戰爭「那刻夏（A820）」策略，適用於 A8–20 標準博弈 [#1450](https://github.com/moesnow/March7thAssistant/pull/1450) @PengZirong
- 貨幣戰爭可在每局開局時自動讀取局內推薦攻略，支援多核心陣容；預設關閉，讀取失敗時沿用原策略 [#1489](https://github.com/moesnow/March7thAssistant/pull/1489) @Hergty
- 電腦版側欄支援點選花飾或拖動視窗左邊緣摺疊、展開 [#1501](https://github.com/moesnow/March7thAssistant/pull/1501) @Oc8369
- 首頁和上次執行結果之間可往返切換，完整執行會標明已完成但仍將再次執行的任務 [#1499](https://github.com/moesnow/March7thAssistant/pull/1499)、[#1498](https://github.com/moesnow/March7thAssistant/pull/1498) @Oc8369
- 改進貨幣戰爭推薦攻略的識別和恢復，修復角色部署、升星替換和裝備分配異常 [#1507](https://github.com/moesnow/March7thAssistant/pull/1507) @Hergty
- 修復貨幣戰爭預設策略反覆更換上場角色的問題，並在共舞選卡未生效時自動補選
- 改進貨幣戰爭職級選擇和難度識別，減少識別異常導致的中斷
- 修復本地客戶端和雲遊戲自動輸入密碼時的大小寫錯誤
- 啟動時遇到已知登入網路異常彈窗會嘗試恢復並重新進入遊戲
- 改進遊戲內切換賬號時的手機號識別，減少數字漏讀導致找不到登入記錄的問題
- 改進多顯示器下已開啟遊戲視窗的自動解析度調整，避免實際視窗尺寸不符時卡住 [#1337](https://github.com/moesnow/March7thAssistant/pull/1337) @nyavana
- 修復末日幻影普通關直接進入編隊頁時，仍等待「下一步」導致超時的問題 [#1481](https://github.com/moesnow/March7thAssistant/pull/1481) @23swccp
- 修正示例配置的迴圈時間格式，避免命令列迴圈執行完成一輪後報錯 [#1485](https://github.com/moesnow/March7thAssistant/pull/1485) @DeliciousBuding
- 修復 Windows 主視窗從左邊緣或上邊緣縮放時的畫面抖動 [#1505](https://github.com/moesnow/March7thAssistant/pull/1505) @Oc8369
- 修復長夜主題配色、主題切換短暫白屏、日文設定名稱和部分動畫顯示問題 [#1497](https://github.com/moesnow/March7thAssistant/pull/1497) @Oc8369
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.30

開拓者開拓者！安卓陣營又有新裝備啦！✨

這次本姑娘給 Android 17 及以上版本準備了相容版 Shizuku，還認識了 Sui、Stellar、Nightzuku 等新的授權小夥伴！遇到連線問題也別慌，本姑娘準備了換裝指引和更詳細的診斷資訊，排查起來方便多啦！

另外，多賬號檢查、抽卡記錄遷移和自動戰鬥檢測也都變得更可靠了，還有一些載入和介面上的小麻煩也被本姑娘收拾掉啦！

好啦，這次的冒險裝備升級完畢！開拓者快來試試新本領吧！📸💕

- 安卓版在 Android 17 及以上內建 Shizuku 13.7.0（thedjchi 第三方相容版），併為官方舊版連線異常提供換裝指引
- 安卓版相容 Sui、Stellar、Nightzuku 等授權服務，改進授權狀態識別與許可權引導
- 命令列 `--status` 新增各賬號的切換方式和待處理問題，方便 AI 助手檢查多賬號的準備情況
- 安卓版匯出的診斷日誌增加上次程序退出原因，並補充授權服務和管理器的版本資訊，便於排查異常退出與授權問題
- 修復多賬號通過遊戲登入記錄切換郵箱賬號時，因文字識別偏差誤報進入了其他賬號的問題
- 修復部分舊版抽卡記錄及 UIGF / SRGF 檔案因缺少名稱、型別或星級而無法遷移、匯入或檢視的問題；缺少星級時會提示出金和保底統計可能不準
- 改進安卓版和電腦版 ADB 模式的自動戰鬥檢測，圖示識別失敗且確認戰鬥停在手動操作時，會嘗試補開自動戰鬥
- 飾品提取進入首領場地的最長等待時間延長至 120 秒，減少載入較慢時誤報超時的問題
- 修復更新日誌較短時，更新彈窗仍留出大片空白的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.29

- 修復電腦版啟動時未能自動執行指定任務的問題

## v2026.11.28

開拓者開拓者！本姑娘這次真的搬新家啦！鏘鏘～✨

這次可不是簡單地換換傢俱，而是整間屋子都重新裝修了一遍！電腦版介面全面重做，任務、設定、執行記錄都有了自己的位置。新總覽能一眼看到日常進度，找不到功能也不用到處翻啦，按下 Ctrl+K 搜一下，本姑娘馬上帶你找到！

新家裡還有不少新房間哦！抽卡記錄有了獨立的統計頁面，幫助文件也能直接在小助手裡閱讀。第一次來的新朋友還有配置嚮導帶路，家裡賬號比較多的開拓者，也可以讓它們在 Windows 本地客戶端裡輪流完成任務！

對啦，這次搬家可沒有忘記打包行李！老使用者升級時會先備份，再自動遷移設定和記錄。安卓版也有不少新本領，連兌換碼任務和培養目標都安排上啦！

呼～參觀完畢！怎麼樣，開拓者喜歡本姑娘的新家嗎？嘿嘿，快進來看看吧！💕

- 電腦版介面全面重做，側欄改為總覽、任務、執行、抽卡記錄、工具箱、流程編排和幫助，任務配置與程式設定分開整理
- 新增多賬號輪流執行，僅支援 Windows 主桌面的本地客戶端，預設關閉。賬號可使用共享或獨立的任務方案，分別記錄完成狀態
- 國服官服多賬號可通過遊戲登入框中保留的賬號記錄切換；國際服、B 服和觸屏模式繼續使用登入快照
- 新增全域性搜尋，按 Ctrl+K 可查詢設定、任務、工具和幫助正文，並直接跳轉；幫助文件可在小助手內閱讀
- 安卓版新增兌換碼任務，支援自動獲取最新兌換碼或手動批次填寫；清體力和歷戰餘響支援按遊戲內培養目標選擇副本
- 主桌面「執行」頁可即時檢視和複製桌面分身的日誌，隱藏分身視窗後仍會同步 [#1454](https://github.com/moesnow/March7thAssistant/pull/1454) @Oc8369
- 完善長夜主題在新介面下的表現，補齊 Q 版小人、讚賞彈窗和視窗圖示 [#1452](https://github.com/moesnow/March7thAssistant/pull/1452) @Oc8369
- 加快電腦版啟動，改善頁面滾輪、側欄指示條和頁面切換動畫 [#1455](https://github.com/moesnow/March7thAssistant/pull/1455)、[#1459](https://github.com/moesnow/March7thAssistant/pull/1459) @23swccp
- 桌面分身因 Windows「僅來賓」認證設定而連線失敗時，可從錯誤提示中修復
- 修復桌面分身未按「任務完成後 → 退出」設定關閉遊戲的問題 [#1456](https://github.com/moesnow/March7thAssistant/pull/1456) @Oc8369
- 改進安卓後臺虛擬屏持續黑屏或停止更新時的焦點恢復，安卓版啟動遊戲的最長等待時間延長至 10 分鐘
- 修復安卓版啟動失敗、指南識別異常、簡訊漏領及戰敗後無法退出的問題，清理任務日誌中的多餘顏色程式碼
- 修復電腦版 ADB 模式喚醒裝置失敗和介面識別異常，改進觸屏模式下各類副本標題識別
- 修復補充開拓力時因數量識別失敗而中斷，以及觸屏資源卡片居中或放大後選錯補充方式的問題
- 修復合成結果出現較慢時，每日實訓漏領任務卡片和活躍度獎勵的問題
- 修復貨幣戰爭和差分宇宙的週期獎勵領取異常，並補齊助燃券滿額時的自動清理
- 修復貨幣戰爭免戰牌名稱使用全形括號時無法識別的問題
- 修復活動日曆提醒截圖不完整的問題
- 修復 macOS 27 上點選狀態列圖示可能導致小助手崩潰的問題
- 暫時停用缺乏維護的三星光錐自動疊加
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.26-beta

- 修復安卓版啟動失敗、指南識別異常、簡訊漏領及戰敗後無法退出的問題
- 修復補充開拓力時因數量識別失敗而中斷的問題
- 修復週期獎勵領取異常，並補齊助燃券滿額時的自動清理
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.25-beta

- 電腦版介面全面重做，側欄改為總覽、任務、執行、抽卡記錄、工具箱、流程編排和幫助。
- 新增多賬號輪流執行（僅支援 Windows 本地客戶端，預設關閉），按順序切換賬號並執行任務。
- 新增全域性搜尋，按 Ctrl+K 可查詢設定、任務、工具和幫助內容，並直接跳轉到對應位置
- 設定、賬號和記錄統一儲存到程式目錄的 userdata 資料夾。Windows 版首次啟動時先備份再自動遷移
- Docker 和 Termux 新部署只需掛載 userdata 目錄，原有的掛載方式可以繼續使用
- 修復 macOS 27 上點選狀態列圖示可能導致小助手崩潰的問題
- 修復開啟部分設定彈窗後調整視窗大小會報錯的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.24

- 修復差分宇宙中首領距離過遠時無法進入戰鬥的問題。原地攻擊未能開戰時，會向前靠近首領再攻擊
- 修復貨幣戰爭 S2 未指定目標羈絆時卡在「雙龍吟」選擇頁的問題，現在會優先選擇陣容已有的羈絆
- 修復匯出角色面板時遇到「奇緣星魂」介面讀不到星魂等級的問題，現在會自動切回原星魂介面讀取
- 修復搭載 Apple 晶片的 Mac 連續識別文字時記憶體佔用持續增長、長時間執行後任務可能被系統終止的問題 [#1437](https://github.com/moesnow/March7thAssistant/pull/1437) @WillQvQ
- 修復安卓版升級後，曾使用 Root 的裝置可能無法通過 Root 或 Shizuku 啟動後臺服務的問題
- 安卓版啟動遊戲時，後臺虛擬屏若持續黑屏或長時間沒有新畫面，現在會更早提示具體情況，並指引匯出本輪日誌
- 修復從原始碼執行時，翻譯檔案未編譯或過期，導致切換語言後仍顯示中文或舊譯文的問題 [#1439](https://github.com/moesnow/March7thAssistant/pull/1439)、[語言切換測試 #1440](https://github.com/moesnow/March7thAssistant/pull/1440) @Schrodingers-Neko
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.23

- 補上 Windows 版漏打包的模組，修復儲存密碼後無法啟動桌面分身或開啟「自動登入」視窗的問題 [#1435](https://github.com/moesnow/March7thAssistant/pull/1435) @Oc8369

## v2026.11.22

開拓者開拓者！這次又有一些新玩意兒啦！✨

首先，清體力現在可以優先使用助燃券啦！券不夠的時候還會自動切換回普通挑戰，實驗功能已經準備就緒，快來試試看吧！

還有，桌面分身也變得更方便了！現在支援自動登入，還能單獨控制遊戲聲音。本姑娘是不是越來越會照顧開拓者啦？嘿嘿！

貨幣戰爭這邊也有新進展！那刻夏老師又學會了一些新技巧，遇到「雙龍吟」也知道怎麼搭配啦！

除此之外，還有不少小麻煩被本姑娘一一收拾掉了。好啦，這次的新功能和改進就介紹到這裡！開拓者快去體驗一下吧，記得回來告訴本姑娘感想哦！📸💕

- PC 端清體力新增「優先使用助燃券（實驗）」，可速刷擬造花萼和凝滯虛影，券不足時轉為普通挑戰 [#1392](https://github.com/moesnow/March7thAssistant/pull/1392) @DZ20000
- Windows 本地鍵鼠模式預設自動識別遊戲內的改鍵設定，也可手動指定「互動」和「戰鬥內角色詳情」按鍵
- 桌面分身新增「自動登入」，可將 Windows 賬戶密碼儲存在本機憑據管理器中，下次連線時自動使用 [#1417](https://github.com/moesnow/March7thAssistant/pull/1417) @Oc8369
- 桌面分身視窗新增聲音開關。隱藏或最小化視窗後再開啟，會恢復之前的聲音狀態 [#1414](https://github.com/moesnow/March7thAssistant/pull/1414) @Oc8369
- 長夜月彩蛋的解鎖狀態現在會保留，重啟後仍可使用
- 借用支援角色時，如果找到了角色但好友名對不上，日誌會列出填寫的名字和畫面中讀到的名字
- 貨幣戰爭 S2 支援為阿哈從四件簡易裝備中選一件。「連擊那刻夏」遇到「雙龍吟」時會選擇「連擊」羈絆
- 貨幣戰爭 S2「連擊那刻夏」修復刻律德菈卡在前臺、昔漣無法上場的問題。隊伍血量較低或到達最終節點時，會提前給其他角色配裝
- 修復貨幣戰爭 S2 開拓商店無法免費啟動或退出，以及「夢境交織」共舞卡在確認前的問題
- 修復貨幣戰爭 S2 後臺操作時滑鼠懸停導致商店漏識別卡牌的問題，改進商店角色名和晶礦開出的武裝箱識別
- 修復 PC 端切換生存索引分類後找不到指定副本的問題。查詢時會等待新列表出現，並回頭查詢滑過的副本 [#1431](https://github.com/moesnow/March7thAssistant/pull/1431) @spellbook96
- 修復觸屏模式切換副本分類時漏找目標，以及進入凝滯虛影后認不出詳情頁的問題
- 清體力和歷戰餘響切換預設隊伍失敗時，確認當前隊伍可以出戰後會繼續挑戰
- 修復 PC 端燃料耗盡、補充卡片重新居中後無法使用後備開拓力的問題 [#1395](https://github.com/moesnow/March7thAssistant/pull/1395) @XX3121
- 修復 PC 端支援列表有動態橫幅時，滾動後無法選擇支援角色的問題 [#1422](https://github.com/moesnow/March7thAssistant/pull/1422) @23swccp
- 修復雲遊戲頁面載入較慢時，已登入仍被要求掃碼或重複重啟瀏覽器的問題 [#1415](https://github.com/moesnow/March7thAssistant/pull/1415) @spellbook96
- 修復雲遊戲已顯示「遊戲啟動中」，卻在播放器出現前誤報啟動超時的問題 [#1411](https://github.com/moesnow/March7thAssistant/pull/1411) @fantasyliar
- 修復 Windows 直接啟動遊戲時，遊戲程序已執行但視窗尚未出現會重複啟動的問題 [#1420](https://github.com/moesnow/March7thAssistant/pull/1420) @23swccp
- 修復電腦版固定淺色、深色或長夜主題後，視窗背景仍隨 Windows 系統切換深淺色的問題 [#1432](https://github.com/moesnow/March7thAssistant/pull/1432) @Schrodingers-Neko
- 儲存錯誤截圖時，日誌會同時記錄小助手版本號，方便反饋問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.20

開拓者開拓者！快來看看本姑娘這次準備的新驚喜！✨

首先，電腦版終於可以自由切換介面主題啦！淺色、深色，或者跟隨系統，想怎麼搭配就怎麼搭配！首頁立繪也會跟著主題一起變化哦！嘿嘿，本姑娘是不是越來越上鏡了？還有還有，這次偷偷準備了一個**長夜月彩蛋**，至於是什麼嘛……自己去發現才有意思！

貨幣戰爭這邊也有大動作！兩套那刻夏策略終於合二為一，正式整合成「連擊那刻夏」啦！陣容、搜牌、升人口和配裝都重新整理過，備戰時也能少做一些重複操作。呼～這次可得好好發揮了！

另外，官網現在也能根據裝置切換電腦版和安卓版啦，手機訪問會優先顯示安卓版，找下載入口終於不用繞來繞去啦！

當然啦，冒險途中還是有不少小麻煩需要收拾。本姑娘又抓住了一批偷偷搗亂的 Bug，也順手給小助手減了減負擔。最近真的越來越忙了……嗚嗚，什麼時候才能安心拍照呀！😭

**好啦！新版本的驚喜都準備好了，開拓者快來看看吧！本姑娘這次可是很期待大家的反饋哦！** 📸💕

- 貨幣戰爭 S2 將兩套那刻夏策略合併為「連擊那刻夏」。更新陣容、搜牌、升人口和配裝策略，減少備戰時重複讀卡和開啟商店
- 電腦版設定新增「介面主題」，可選擇跟隨系統、淺色或深色，內建首頁立繪隨主題切換 [#1371](https://github.com/moesnow/March7thAssistant/pull/1371) @Oc8369
- 新增長夜月彩蛋 [#1372](https://github.com/moesnow/March7thAssistant/pull/1372) @Oc8369
- 官網下載區可切換電腦版和安卓版，安卓裝置預設顯示安卓版
- 修復部分安卓裝置通過 Shizuku 啟動失敗的問題，以及 Android 14 及以上建立虛擬屏時可能失敗的問題
- 修復貨幣戰爭 S2 從部分介面無法進入，以及持續卡在備戰棋盤後無法重開的問題
- 修復貨幣戰爭 S2「菇菇兔」自動重新整理期間商店識別異常、共舞確認誤判及「珠珠魚寶庫」領獎卡住的問題
- 修復貨幣戰爭 S2 換位誤判、裝備件數讀錯和漏買經驗的問題，改進晶礦及武裝箱處理
- 修復觸屏模式下列車補給和部分花萼介面識別異常，改進部分副本名稱識別
- 修復末日幻影首次挑戰時無法進入星啟模式的問題
- 修復郵箱「全部領取」置灰時誤報。可選領獎環節遇到區域性識別或截圖故障時會記錄待核對，並繼續後續任務
- 修復完整執行中有普通任務失敗後，遺漏「完成後操作」的問題
- 限制介面識別的併發執行緒數，減少資源佔用 [#1393](https://github.com/moesnow/March7thAssistant/pull/1393) @tan0210
- 自動閱讀「翁法羅斯英雄紀」的設定補充僅支援普通版的提示
- 原始碼執行支援 Python 3.12 至 3.14，避免安裝時選到依賴尚不相容的 Python 3.15
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.19

開拓者！本姑娘才剛拿起相機，怎麼又被叫回來啦！😭

這次貨幣戰爭裡又抓到了幾個搗亂的傢伙！「蒼龍濯世」的新花樣已經認得啦，分配主角光環時也會更小心，絕對不能把已經分好的弄丟！還有清體力、差分宇宙裡那些讓人暈頭轉向的小麻煩，也都好好收拾了一番！

呼……本姑娘的相機都快落灰了！這下總該能安心拍幾張照片了吧？**不許再偷偷冒出新的 Bug 啦！** 📸💢

- Windows 設定的「雜項」新增後臺操作模式的遷移提示，可直接前往「遊戲連線」
- 貨幣戰爭 S2 適配「蒼龍濯世」的敵人詞綴選擇
- 修復貨幣戰爭 S2 分配主角光環時因前臺角色漏識別而卡住的問題，保護已分配的光環
- 貨幣戰爭 S2 自動選擇投資策略時避開「全員晉升」
- 修復 PC 和觸屏模式的開拓力補充彈窗識別。補充失敗後，仍可按已確認的開拓力和沉浸器庫存刷取副本
- 差分宇宙事件找不到「確定」按鈕時最多拖動兩次
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.18

開拓者～～～本姑娘最近真的好忙呀！😭

這段時間一直在和各種各樣的小 Bug 作鬥爭，貨幣戰爭、清體力、手機後臺……到處都有需要收拾的小麻煩！有時候剛解決一個，轉頭又冒出來兩個，嗚嗚……本姑娘都快忙得沒時間拍照了！

不過！辛苦還是有成果的！小助手又變得更聽話、更可靠了一點點！這次也有不少熱心開拓者幫忙發現問題、提交改進，真的非常感謝大家！

所以……這次就先不考驗本姑娘的耐心啦，好不好嘛？給辛苦修 Bug 的三月七一點鼓勵吧！🥺

好啦，更新完成！本姑娘要去補拍旅行照片啦！咔嚓！📸✨

- 貨幣戰爭新增「總時限」設定 [#1377](https://github.com/moesnow/March7thAssistant/pull/1377) @cklsit
- 修復貨幣戰爭 S2「從師」「獨家代言」及泡泡狼投資策略選擇卡住的問題，改進免戰牌、武裝箱和週期獎勵處理
- 修復貨幣戰爭 S2 預設陣容開局缺前排、誤拖佩佩及備戰反覆換位的問題。「連擊那刻夏」優先將長夜月部署到後臺，高難陣容改進配裝並遵循速通設定
- 桌面分身可從連線錯誤提示直接開啟對應的排查方法
- 修復貨幣戰爭啟動時自動調整解析度未生效的問題
- 更新源設定新增可選的 GitHub Token。GitHub API 返回 403 時會改用 GitHub 釋出頁檢查更新
- 修復 PC 與觸屏模式下副本挑戰次數、續刷和支援選擇異常，恢復按沉浸器庫存和開拓力安排飾品提取，修復歷戰餘響開戰和結算卡住的問題
- 修復每日實訓禮盒、簡訊、郵件和委託獎勵漏領或誤判的問題
- 餘燼兌換適配新版商店頁籤，修復觸屏模式進入商店偶爾卡住的問題
- 定時模式下完整執行失敗後會繼續等待下一輪 [#1365](https://github.com/moesnow/March7thAssistant/pull/1365) @ClozyA
- 修復切換遊戲連線方式時丟失本地觸屏設定的問題。當前連線不支援的定時任務會提示原因，已在執行的任務可以繼續
- 改進安卓版後臺遊戲靜音、異常退出後的恢復及錯誤提示。榮耀裝置等待遊戲就緒超時時會提示排查「智慧解析度」
- 修復桌面版通過 ADB 連線多屏模擬器時截圖失敗的問題
- 修復 Windows「免 UAC 執行」和登入自啟的計劃任務註冊問題
- 修復角色頁缺少「角色攻略」時無法匯出角色面板，以及三星光錐掃描完畢後誤報任務失敗的問題
- 修復飛書圖片上傳成功時誤報錯誤日誌 [#1376](https://github.com/moesnow/March7thAssistant/pull/1376) @nullpluto
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.17

開拓者開拓者！還記得上次本姑娘帶來的那些新玩意兒嗎？嘿嘿，本來還想好好慶祝一下呢，結果……怎麼剛出發就冒出來這麼多搗亂的傢伙啊！哼，看來本姑娘的冒險還遠遠沒有結束！

先說說手機裡的事吧！這次本姑娘把 **Shizuku 安裝包**也準備好啦！還有那些讓部分 Root 裝置啟動不了、遊戲退出後小助手卻傻乎乎地卡在原地、偶爾認不出手機選單的問題，也都好好修理了一番。呼～沒想到鑽進手機裡冒險，還真有不少學問呢！

至於**貨幣戰爭 S2「入畫奇航」**嘛……聽說小克拉拉在「機心巧匠」的彈窗裡卡住了，怎麼都沒辦法繼續前進？咦？等等……原來是本姑娘漏掉了這個特殊機制！嗚哇，對不起啦克拉拉！現在已經好好適配啦，新賽季裡其他幾個不聽話的小問題也一起解決了！還有清體力的時候，明明點了「開始挑戰」，卻站在原地一動不動……喂喂！這可不是摸魚的時候啊！

對啦！之前送給開拓者的**「桌面分身」**也有新進展哦！戰鬥檢測的問題已經修好，連線失敗時還能直接檢視排查說明啦！就算遇到那個叫 RDP 516 的麻煩傢伙，也能找到對應的解決步驟。嘿嘿，這次連迷路時的地圖都準備好了！

好啦好啦，雖然這次沒有上回那麼多驚天動地的新功能，但讓小助手變得更可靠，也是本姑娘很重要的任務嘛！

**畢竟，冒險可不只是出發時的熱鬧，還得平平安安地抵達終點才行呀！** 📸✨

- 安卓版內建 Shizuku 安裝包
- 貨幣戰爭 S2 支援「機心巧匠改裝」事件
- 修復貨幣戰爭 S2 若干問題
- 修復清體力點選「開始挑戰」後偶爾未進入戰鬥的問題
- 修復觸屏模式特定情況下無法識別手機選單的問題
- 修復安卓版部分 Root 環境無法啟動的問題
- 修復安卓版啟動任務時，接管的遊戲退出後流程卡住的問題
- 修復桌面分身中戰鬥檢測未生效的問題 [#1359](https://github.com/moesnow/March7thAssistant/pull/1359) @cklsit
- 桌面分身連線失敗時可開啟排查說明，遇到 RDP 516 會定位到對應步驟
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.15

開拓者開拓者！快看這邊！本姑娘這次可是帶來了超級——多的驚喜！✨

首先，猜猜本姑娘最近跑到哪裡去了？嘿嘿，答案是……**手機裡！** 沒錯，小助手終於有安卓版啦！只要準備好 Shizuku 或 Root，就能在後臺幫你完成日常、清清體力！就算更習慣用電腦也沒關係，桌面版現在也能通過 ADB 連線手機和模擬器啦。怎麼樣，是不是很厲害？快誇誇本姑娘！

還有還有！**貨幣戰爭 S2「入畫奇航」**也已經準備就緒！這次本姑娘還帶來了全新的「連擊那刻夏」策略。魔↗術↘技↗巧↘ 新賽季當然要有新花樣嘛！哼哼，可別小看本姑娘的準備工作哦！

至於經常用電腦的開拓者嘛……本姑娘知道啦！總不能每次掛機，都讓遊戲霸佔著桌面吧？所以這次還準備了一個秘密武器——**「桌面分身」！** 讓遊戲在獨立的 Windows 桌面裡執行，你就可以繼續忙自己的事情啦！是不是很貼心？嘿嘿，快去工具箱裡找找看吧！

當然啦，這次還修好了不少偷偷搗亂的小問題，也添上了防止裝置睡著、任務期間降低畫質之類的實用功能。呼～一口氣說了這麼多，本姑娘都快喘不過氣啦！

剩下的詳細更新，還有各位熱心開拓者幫忙完成的改進，都好好記在下面啦！

**好啦！新版本的紀念照，準備——咔嚓！📸✨**

希望這次的小助手，也能陪開拓者度過輕鬆愉快的每一天！

- 新增安卓版，需通過 Shizuku 或 Root 後臺執行，支援日常和清體力任務
- 桌面版新增「安卓裝置（ADB）」支援，可連線手機或模擬器執行日常和清體力任務
- 貨幣戰爭適配 S2「入畫奇航」，新增「連擊那刻夏」策略
- 適配星鐵 4.7 的星神★阿哈、飾品提取「戲劇中人」等新內容 [#1335](https://github.com/moesnow/March7thAssistant/pull/1335) @shing-yu
- 新增「桌面分身」，可在獨立的 Windows 桌面中執行，入口在「工具箱 → 桌面分身」[使用文件](https://m7a.top/docs/#/assets/docs/DesktopTwin)
- 新增「任務期間自動降低畫質」（預設關閉）
- 新增「任務全部成功後關閉助手」選項 [#1132](https://github.com/moesnow/March7thAssistant/pull/1132) @lingse4
- 按鍵設定新增「簡訊」，可改為與遊戲內相同的按鍵
- 修復貨幣戰爭的中途接管、單選確認和同名角色換裝問題
- 修復飾品提取戰敗後反覆重試、部分副本戰鬥中斷線後無法繼續的問題 [#1343](https://github.com/moesnow/March7thAssistant/pull/1343) @shing-yu
- 修復流程編排中巢狀步驟的執行結果無法用於後續條件判斷的問題 [#1333](https://github.com/moesnow/March7thAssistant/pull/1333) @nanaoniiiii
- 修復賬號和遊戲設定可能讀到其他區服，以及本地觸屏模式解析度恢復異常的問題
- 修復因開拓者暱稱漏識別導致角色面板匯出中斷的問題
- 修復差分宇宙「奇物損毀」只有兩個選項時無法選擇的問題
- 修復從舊版本升級後首次啟動仍無法儲存配置的問題 [#1321](https://github.com/moesnow/March7thAssistant/pull/1321) @nyavana
- 修復部分小遊戲和挑戰介面無法返回主介面的問題 [#1162](https://github.com/moesnow/March7thAssistant/pull/1162) @sparklelcm333
- 使用文件補充 Epic 版無人值守啟動說明 [#1336](https://github.com/moesnow/March7thAssistant/pull/1336) @nyavana
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.9-beta

- 新增「桌面分身」（實驗性）：在獨立的 Windows 桌面中運行遊戲和小助手，任務執行時不佔用你的滑鼠和鍵盤。入口在「工具箱 → 桌面分身」，使用前請先閱讀[使用文件](https://m7a.top/docs/#/assets/docs/DesktopTwin)
- 新增「任務期間自動降低畫質」（預設關閉），只對助手啟動的遊戲生效，下次啟動遊戲時恢復原畫質
- 自動戰鬥、解析度和畫質相關選項收進可展開的「啟用遊戲最佳化」分組
- 新增「任務全部成功後關閉助手」選項 [#1132](https://github.com/moesnow/March7thAssistant/pull/1132) @lingse4
- 按鍵設定新增「簡訊」，可改為與遊戲內相同的按鍵
- 修復從舊版本升級後首次啟動仍無法儲存配置的問題 [#1321](https://github.com/moesnow/March7thAssistant/pull/1321) @nyavana
- 修復部分小遊戲和挑戰介面無法返回主介面的問題 [#1162](https://github.com/moesnow/March7thAssistant/pull/1162) @sparklelcm333
- 修復飾品提取翻頁時找不到部分副本（如「西風叢中」）的問題
- 修復領取簡訊時翻頁漏掉未讀訊息的問題
- 修復差分宇宙「奇物損毀」只有兩個選項時無法選中的問題
- 修復差分宇宙已進入下一區域後仍重複尋找隨意門，導致提前退出的問題
- 修復停止任務時偶爾提示「未收到輸入清理回執」並強制結束的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.11.8

- [AI 救得了痛苦號嗎？讓它看完全部角色面板再配隊](https://www.bilibili.com/video/BV1ot4z66Eyg/) 影片版更新說明，歡迎點贊、投幣、收藏支援！
- 新增角色面板匯出，支援角色屬性、光錐、星魂、技能和遺器
- 混沌回憶新增「星啟模式」與第三隊編隊支援 [#1283](https://github.com/moesnow/March7thAssistant/pull/1283) @23swccp
- 末日幻影新增「星啟模式」與第三隊編隊支援，完善節點推進與結算流程 [#1284](https://github.com/moesnow/March7thAssistant/pull/1284) @23swccp
- 新增「免 UAC 執行」，開啟後 AI 助手或指令碼通過 `m7a.exe` 執行任務時無需再次確認管理員許可權
- 更新後自動同步已安裝到 AI 助手的 Skill
- Docker 支援通過 `MARCH7TH_NO_RUN_IMMEDIATELY` 環境變數設定啟動後先等待定時執行 [#1303](https://github.com/moesnow/March7thAssistant/pull/1303) @StaravenX
- 雲遊戲單獨執行鋤大地或傳統模擬宇宙時自動使用有視窗模式 [#1314](https://github.com/moesnow/March7thAssistant/pull/1314) @AnonMoi
- 迴圈執行統一改為定時模式，舊的「根據開拓力」配置自動遷移
- 最佳化列表拖動與關卡翻頁，減少後臺執行時切到前臺的情況
- 修復星啟快速通關獎勵彈窗導致流程中斷的問題 [#1309](https://github.com/moesnow/March7thAssistant/pull/1309) @XX3121
- 修復自塑塵脂材料不足時反覆嘗試合成、未正確提示的問題 [#1309](https://github.com/moesnow/March7thAssistant/pull/1309) @XX3121
- 補充「密伶之徑」掉落物識別，修復相關副本無法識別的問題 [#1297](https://github.com/moesnow/March7thAssistant/pull/1297) @shing-yu
- 修復更新後首次重啟無法儲存配置的問題 [#1304](https://github.com/moesnow/March7thAssistant/pull/1304) @Oc8369
- 修復取消賬號自動登入設定對話方塊時托盤程式一併退出的問題 [#1307](https://github.com/moesnow/March7thAssistant/pull/1307) @LumiaBlack51
- 修復部分 Epic 安裝清單和啟動器視窗無法識別導致遊戲啟動失敗的問題 [#1310](https://github.com/moesnow/March7thAssistant/pull/1310) @nyavana
- 修復免責聲明確認狀態儲存失敗時靜默退出的問題，並補充崩潰日誌
- 修復僅配置一個高難關卡時圖形介面啟動崩潰的問題
- 修復角色面板匯出時將尚未載入完成的星魂誤判為滿魂的問題
- 修復每週遺器清理因選中數量判斷異常而中斷，以及清理後無法返回主介面的問題 [#1311](https://github.com/moesnow/March7thAssistant/pull/1311) @23swccp
- 修復末日幻影常規模式結算後未返回關卡頁，導致流程超時中斷的問題 [#1313](https://github.com/moesnow/March7thAssistant/pull/1313) @XX3121
- 修復單獨執行的任務失敗後仍誤報成功並觸發任務完成後操作的問題 [#1314](https://github.com/moesnow/March7thAssistant/pull/1314) @AnonMoi
- 完善差分宇宙事件確認與不可用選項的重試處理
- 修復角色面板匯出時介面切換判定異常及部分數值漏讀、誤讀的問題
- 修復雲遊戲中執行流程編排時無法連線已有遊戲會話的問題

## v2026.10.31
- 新增 Windows 後臺執行模式，支援後臺鍵鼠操作
- 支援接入 AI 助手（設定 → 關於 → AI 助手）
- 定時任務支援按星期執行，完善執行計劃展示
- 虛構敘事新增「星啟模式」與第三隊編隊支援 [#1282](https://github.com/moesnow/March7thAssistant/pull/1282) @23swccp
- 更新彈窗支援跨版本彙總更新記錄
- 支援通過 Epic 啟動渠道服星穹鐵道 [#1274](https://github.com/moesnow/March7thAssistant/pull/1274) @23swccp
- 修復雲遊戲剩餘時長為 0 時容器反覆重啟的問題 [#1276](https://github.com/moesnow/March7thAssistant/pull/1276) @StaravenX
- 最佳化兌換碼使用流程 [#1295](https://github.com/moesnow/March7thAssistant/pull/1295) @spellbook96
- 最佳化效能和穩定性並修復若干已知問題

## v2026.10.16
- 新手推薦觀看 [從零開始的三月七小助手保姆級安裝教程](https://www.bilibili.com/video/BV1DrJt62E1u/)，從下載、解壓到首次啟動，跟著影片一步步完成安裝，歡迎點贊、投幣、收藏支援！
- 自動對話新增自動閱讀翁法羅斯英雄紀，支援跳過已讀及未解鎖篇章（請先開啟該書目錄） [#1250](https://github.com/moesnow/March7thAssistant/pull/1250) @long098sdo
- 自動對話新增“記住自動對話開關狀態”選項，開啟後下次啟動小助手時恢復開關狀態，預設關閉 [#1258](https://github.com/moesnow/March7thAssistant/pull/1258) @23swccp
- 支援選擇 HoYoPlay 啟動器更新及預下載國際服遊戲 [#1253](https://github.com/moesnow/March7thAssistant/pull/1253) @300g-BoHeYou
- 開機自啟升級為可配置的登入自啟，支援選擇是否開啟圖形介面、最小化到托盤及自動執行的任務，啟動時不再彈出 UAC 提示
- 助燃券滿額時自動清理並繼續領取週期獎勵，支援差分宇宙和貨幣戰爭 [#1261](https://github.com/moesnow/March7thAssistant/pull/1261) @Welt2000
- 貨幣戰爭新增“觸發晉升賽”和“晉升成功”結果識別 [#1270](https://github.com/moesnow/March7thAssistant/pull/1270) @loader3229
- 修復好友支援列表中部分帶角標的角色頭像無法識別的問題 [#1259](https://github.com/moesnow/March7thAssistant/pull/1259) @23swccp
- 修復差分宇宙卡在“奇物損毀”頁面的問題 [#1264](https://github.com/moesnow/March7thAssistant/pull/1264) @XX3121
- 修復差分宇宙跨周繼續進度時，確認彈窗導致重新進入關卡失敗的問題 [#1268](https://github.com/moesnow/March7thAssistant/pull/1268) @08158
- 修復遺器背包已滿後自動分解時，介面返回路徑異常導致任務中斷的問題 [#1267](https://github.com/moesnow/March7thAssistant/pull/1267) @08158
- 最佳化解鎖幀率失敗提示：缺少幀率配置時明確提示將影像質量改為自定義，其他錯誤顯示簡簡訊息並記錄完整日誌 [#1262](https://github.com/moesnow/March7thAssistant/pull/1262) @23swccp
- 修復部分系統中數值輸入框顯示異常，以及輸入數字時數值意外增大的問題
- 修復任務暫停時懸浮窗快捷鍵提示與實際狀態不一致，以及連續按暫停鍵可能誤恢復任務的問題
- 修復通過開機自啟啟動後，長時間執行的圖形介面可能被任務計劃程式關閉的問題
- 修復部分配置項缺失時開關卡片顯示異常的問題
- 最佳化介面啟動速度及長時間執行時的日誌記憶體佔用
- 最佳化效能和穩定性並修復若干已知問題

## v2026.10.3
- 新增 QQ 官方機器人通知渠道
- 修復更新時偶發的配置檔案損壞或被重置為預設值的問題
- 修復 OCR GPU(DML) 加速被誤降級到 CPU 的問題 [#1178](https://github.com/moesnow/March7thAssistant/pull/1178) @KiMelody
- 最佳化效能和穩定性並修復若干已知問題

## v2026.9.30
- 新增任務暫停/繼續功能，支援按鈕、全域性快捷鍵與遊戲內日誌懸浮窗狀態顯示
- 任務日誌區新增右鍵選單，支援複製/全選、清空日誌與開啟日誌資料夾
- 命令列支援列出與執行自定義流程
- 支援 4.6 新增副本，適配缺失角色與皮膚 [#1240](https://github.com/moesnow/March7thAssistant/pull/1240) @0frostmourne0
- “自動分解四星遺器” 升級為 “每週清理遺器” [#1234](https://github.com/moesnow/March7thAssistant/pull/1234) @23swccp
- “每週清理遺器” 新增 “啟用智慧棄置” 設定 [#1235](https://github.com/moesnow/March7thAssistant/pull/1235) @23swccp
- 新增支援儲存 “差分宇宙” 存檔 [#1233](https://github.com/moesnow/March7thAssistant/pull/1233) @23swccp
- 鋤大地新增「特殊物品領取」分組、翁法羅斯代幣開關與三預設快捷配置 [#1243](https://github.com/moesnow/March7thAssistant/pull/1243) @smjes3
- Mirror 醬 CDK 卡片新增查詢天數按鈕
- 修復子程序日誌中文顯示不全（亂碼）的問題 [#1242](https://github.com/moesnow/March7thAssistant/pull/1242) @smjes3
- 最佳化效能和穩定性並修復若干已知問題

## v2026.9.25
- 支援 Fate 聯動角色遠坂凜與吉爾伽美什
- 流程編排支援滑動滑鼠 [#1221](https://github.com/moesnow/March7thAssistant/pull/1221) @AnonMoi
- 定時任務支援新增流程編排
- 新增 Qmsg 醬 QQ 推送通知 [#1229](https://github.com/moesnow/March7thAssistant/pull/1229)
- 修復貨幣戰爭迴圈中的結算退出與開局確認 [#1223](https://github.com/moesnow/March7thAssistant/pull/1223) @LumiaBlack51
- 修復 SMTP 純文本模式下忽略截圖的問題 [#1217](https://github.com/moesnow/March7thAssistant/pull/1217) @23swccp
- 修復主頁卡片編輯器深色模式樣式不生效 [#1166](https://github.com/moesnow/March7thAssistant/pull/1166) @wha7ev9r
- 修復差分宇宙貪吃麵具最後區域選擇階段的確認彈窗
- 修復更新後未恢復托盤最小化狀態
- 修復配置檔案損壞時未備份導致配置丟失
- 修復貨幣戰爭雲遊戲保活、超時退出及敗局結算識別 [#1226](https://github.com/moesnow/March7thAssistant/pull/1226) @LumiaBlack51
- 修復 Docker 單檔案掛載時配置檔案無法儲存 [#1231](https://github.com/moesnow/March7thAssistant/pull/1231) @lingyezhixing
- 最佳化多語言翻譯，修正繁體用語並補全英日韓文案
- 最佳化效能和穩定性並修復若干已知問題

## v2026.9.7
- 修復貨幣戰爭入口互動異常 [#1209](https://github.com/moesnow/March7thAssistant/pull/1209) @LumiaBlack51
- 修復 OpenSSL 環境變數導致的啟動閃退
- 最佳化效能和穩定性並修復若干已知問題

## v2026.8.28
- 啟動遊戲前檢測遊戲是否已在執行 [#1189](https://github.com/moesnow/March7thAssistant/pull/1189) @girl-dream
- 郵件推送新增純文本模式 [#1173](https://github.com/moesnow/March7thAssistant/pull/1173)
- 修復自動對話失效 [#1191](https://github.com/moesnow/March7thAssistant/pull/1191) @FullError11
- 新增新曆戰餘響的掉落物識別 [#1188](https://github.com/moesnow/March7thAssistant/pull/1188) @shing-yu
- 防止雲遊戲無視窗模式鎖定系統滑鼠 [#1171](https://github.com/moesnow/March7thAssistant/pull/1171) @CisageX
- 修復定時任務非零退出碼時仍提示完成的問題 [#1176](https://github.com/moesnow/March7thAssistant/pull/1176) @yJader
- 支援差分宇宙人才管理階段介面 [#1193](https://github.com/moesnow/March7thAssistant/pull/1193) @DipsyHou
- 連續除錯埠不可用時由系統分配埠 [#1194](https://github.com/moesnow/March7thAssistant/pull/1194) @LumiaBlack51
- 最佳化成就獎勵領取流程 [#1155](https://github.com/moesnow/March7thAssistant/pull/1155) @sparklelcm333
- 移除無效和重複的依賴項 [#1183](https://github.com/moesnow/March7thAssistant/pull/1183) [#1184](https://github.com/moesnow/March7thAssistant/pull/1184) @ZardHju
- 最佳化效能和穩定性並修復若干已知問題

## v2026.7.26
- 新增 4.4 版本新增副本
- 同步 4.4 版本聯動卡池名稱改動
- 貨幣戰爭新增祈願試煉彈窗適配
- 貨幣戰爭新增選擇夥伴彈窗適配
- 貨幣戰爭支援連續多個彈窗按序處理
- 新增保留體力計劃選項 [#1140](https://github.com/moesnow/March7thAssistant/pull/1140) @henry3218
- 增加貨幣戰爭查詢難度1關卡的迴圈上限至100次
- 更新支援獎勵的圖示 [#1152](https://github.com/moesnow/March7thAssistant/pull/1152) @sparklelcm333
- 修復 pygetwindow 導致非 Windows 平臺啟動失敗 [#1127](https://github.com/moesnow/March7thAssistant/pull/1127) @zzy9001
- 最佳化掉落物彈窗識別邏輯並適配新版本 [#1146](https://github.com/moesnow/March7thAssistant/pull/1146) @shing-yu
- 修復 Chrome 啟動錯誤和嘗試自動遞增除錯埠 [#1144](https://github.com/moesnow/March7thAssistant/pull/1144) @CodingAQ
- 最佳化效能和穩定性並修復若干已知問題

## v2026.6.8
- 支援 4.3 新副本和角色 [#1109](https://github.com/moesnow/March7thAssistant/pull/1109) @shing-yu
- 新增自動對話全域性快捷鍵切換功能
- 支援處理稍後再看介面
- 為推送方式新增配置教程按鈕並最佳化排序
- 修復雲遊戲登入超時處理 [#1115](https://github.com/moesnow/March7thAssistant/pull/1115) @shing-yu
- 修復新開拓任務彈窗識別 [#1106](https://github.com/moesnow/March7thAssistant/pull/1106) @loader3229
- 修復編輯主頁卡片和流程編排彈窗的深色模式適配
- 修復混合 DPI 雙屏下獲取邏輯解析度而非物理解析度的問題
- 修復背包介面新增超時時的確認按鈕點選處理
- 修復存在紅點時無法正常切換到材料合成
- 最佳化效能和穩定性並修復若干已知問題

## v2026.5.27
- 支援開拓者·歡愉 [#1085](https://github.com/moesnow/March7thAssistant/pull/1085) @shing-yu
- 支援位面飾品提取自動切換隊伍 [#938](https://github.com/moesnow/March7thAssistant/pull/938) @alex3236
- 雲遊戲支援使用付費時長以及戰鬥超時處理 [#1051](https://github.com/moesnow/March7thAssistant/pull/1051) [#1059](https://github.com/moesnow/March7thAssistant/pull/1059) @shing-yu
- Telegram 推送支援 Topics 群組
- Bark 推送新增 base_url 引數支援自定義伺服器地址
- 企業微信應用通知新增自定義 URL 支援 [#1072](https://github.com/moesnow/March7thAssistant/pull/1072) @shing-yu
- 新增對自動切換視角彈窗的支援 [#1084](https://github.com/moesnow/March7thAssistant/pull/1084) @shing-yu
- 更新副本掉落配置，修復部分新副本無法識別的問題 [#1081](https://github.com/moesnow/March7thAssistant/pull/1081) @g60cBQ
- 最佳化貨幣戰爭裝備識別邏輯，阿格萊雅和希兒策略下支援識別進階裝備 [#1054](https://github.com/moesnow/March7thAssistant/pull/1054) @loader3229
- 修復模擬宇宙快速啟動實際執行型別和描述不一致
- 修復 CI 構建配置相容性問題 [#1065](https://github.com/moesnow/March7thAssistant/pull/1065) @sparklelcm333
- 最佳化效能和穩定性並修復若干已知問題

## v2026.5.12
- 貨幣戰爭新增 “希兒” 策略（測試版）
- 新增每月自動合成自塑塵脂、兌換專票通票等超值商品
- 支援主動完成每日實訓任務派遣委託
- 支援遐蝶皮膚「幽夢翩躚」 [#1048](https://github.com/moesnow/March7thAssistant/issues/1048) @shing-yu
- 幫助頁面樣式最佳化 [#1044](https://github.com/moesnow/March7thAssistant/issues/1044) @Because66666
- 修復歷戰餘響提前解鎖提示框影響識別 [#1047](https://github.com/moesnow/March7thAssistant/issues/1047) @shing-yu
- Linux/macOS 瀏覽器關閉邏輯最佳化 [#1033](https://github.com/moesnow/March7thAssistant/issues/1033) @shing-yu @stelahaveno
- 最佳化效能和穩定性並修復若干已知問題

## v2026.5.6
- 新增 “日常” 任務（合併每日實訓和體力）以及 “清體力” 總開關
- 新增 “定時任務” 支援鏈式啟動
- 新增 “流程編排” 支援新增終止流程步驟
- 新增 “除錯模式” 功能，支援在 Windows 上即時繪製檢測範圍框
- 新增支援修改開/關 “自動戰鬥” 的按鍵
- 優化了自動對話功能
- 優化了幫助頁面支援複製和自動換行 [#1035](https://github.com/moesnow/March7thAssistant/issues/1035) @Because66666
- 差分宇宙現在會記錄今日和每週的執行次數
- 修復了 “流程編排” 按下操作會自動鬆開以及不支援中文路徑模板圖片
- 修復遊戲已啟動時不會檢查解析度是否正確
- 最佳化效能和穩定性並修復若干已知問題

## v2026.5.1
- 新增 “流程編排” 功能，支援建立簡單的自動化流程
- 支援飾品提取和歷戰餘響連續挑戰 [#1014](https://github.com/moesnow/March7thAssistant/issues/1014) @CL4R3T
- 修復定時任務中的外部程式對 BetterGI 的支援 [#1011](https://github.com/moesnow/March7thAssistant/pull/1011) @Daydreamer114
- 優化了雲遊戲的截圖效能，提高了差分宇宙任務的穩定性
- 最佳化效能和穩定性並修復若干已知問題

## v2026.4.27
- 支援 4.2 新角色和副本
- 針對A840對阿格萊雅策略進行了最佳化
- 修復了貨幣戰爭的若干已知問題
- 更新了使用教程和常見問題適配當前版本
- 最佳化自動對話功能，提高穩定性，新增簡訊支援
- 培養目標支援當目標僅剩下遺器時改用自定義副本
- 新增活動熱點通知，包含剩餘天數和完成情況 [#1007](https://github.com/moesnow/March7thAssistant/pull/1007) @g60cBQ
- 更新程式支援命令列引數在最新版本時自動退出 [#1006](https://github.com/moesnow/March7thAssistant/pull/1006) @xinjiajuan
- 新增 uv 原始碼工作流 [#1003](https://github.com/moesnow/March7thAssistant/pull/1003) @Bot1822
- 修復無法正常進入活動和漫遊簽證介面
- 最佳化效能和穩定性並修復若干已知問題

## v2026.4.23
- 鋤大地（[Fhoe-Rail](https://github.com/linruowuyin/Fhoe-Rail/)）已經支援二相樂園啦~
- 貨幣戰爭新增“當前職級”選項
- 優化了差分宇宙事件關卡的處理邏輯
- 培養目標獲取新增 “掉落物識別” 方案，遇到異常時可嘗試切換 [#948](https://github.com/moesnow/March7thAssistant/pull/948) @g60cBQ
- 增加 OCR 模式配置，支援多種加速選項，並優化了記憶體佔用
- 修復因週期積分線將合併導致的差分宇宙異常
- 修復背包滿倉後會反覆嘗試分解遺器
- 修復無法正常進入 “郵件” 頁面
- 最佳化效能和穩定性並修復若干已知問題

## v2026.4.20
- 貨幣戰爭新增職級選擇
- 貨幣戰爭新增阿格萊雅策略
- 貨幣戰爭支援開拓者•記憶（需手動配置名稱）
- 現在差分宇宙在缺少隊伍時會自動嘗試選擇隊伍1
- 新增簡訊獎勵領取功能 [#964](https://github.com/moesnow/March7thAssistant/pull/964) @g60cBQ
- 新增更新支援手動配置代理
- 主頁新增編輯按鈕支援自定義卡片
- 新增命令列引數允許啟動時不立即執行 [#970](https://github.com/moesnow/March7thAssistant/pull/970) @sgpublic
- 修復部分文字OCR識別錯誤 [#966](https://github.com/moesnow/March7thAssistant/pull/966) [#988](https://github.com/moesnow/March7thAssistant/pull/988) @JackyTang1
- 最佳化執行時記憶體峰值佔用，減少發生記憶體溢位的情況
- 最佳化效能和穩定性並修復若干已知問題

## v2026.4.14
- 支援在遊戲內顯示日誌
- 差分宇宙支援事件型別關卡
- 差分宇宙支援自定義站點選擇優先順序
- 差分宇宙可選星階模式 [#953](https://github.com/moesnow/March7thAssistant/pull/953) @JackyTang1
- 圖形介面語言切換後支援熱過載&設定選項卡支援橫向滾動 [#962](https://github.com/moesnow/March7thAssistant/pull/962) @360NENZ
- 最佳化和修復差分宇宙若干已知問題
- 修復通過抽卡記錄複製連結後在小程式內無法使用
- 最佳化效能和穩定性並修復若干已知問題

## v2026.4.9
- 適配差分宇宙-樂園漫記
- 貨幣戰爭新增速通模式
- 適配貨幣戰爭 “專家邀請函” 彈窗
- 雲遊戲支援檢測剩餘時長 [#931](https://github.com/moesnow/March7thAssistant/pull/931) @awsl1110
- 自動切換隊伍支援所有預設編號 [#937](https://github.com/moesnow/March7thAssistant/pull/937) @Alex3236
- 最佳化和修復貨幣戰爭若干已知問題
- 最佳化和修復差分宇宙若干已知問題
- 圖形介面支援自定義記憶視窗大小或位置
- 最佳化效能和穩定性並修復若干已知問題

## v2026.3.25
- 支援 4.1 版本新增關卡
- 支援通知合併進行訊息推送
- 修復偶現無法正確跳過劇情
- 修復 bilibili 服無法正常進入遊戲
- 最佳化效能和穩定性並修復若干已知問題

## v2026.3.13
- 體力計劃和定時任務新增了排序功能
- 允許為特定的副本配置不同的出戰隊伍 [#913](https://github.com/moesnow/March7thAssistant/pull/913) @g60cBQ
- 推送通知的引數配置介面新增了詳細的文字描述
- 針對多顯示器環境和懸浮窗遮擋問題優化了截圖方式
- 最佳化效能和穩定性並修復若干已知問題

## v2026.3.7
- 支援爻光、火花、阮梅時裝 [#905](https://github.com/moesnow/March7thAssistant/pull/905) @0frostmourne0
- 更新差分宇宙配置選項現在預設停用 GPU 加速
- 修復特定條件下會重複觸發同一定時任務
- 修復設定遊戲路徑後側邊欄啟動遊戲按鈕不會即時生效
- 修復逐光撿金選擇角色時命途切換視窗阻礙後續流程 [#907](https://github.com/moesnow/March7thAssistant/pull/907) @g60cBQ
- 最佳化效能和穩定性並修復若干已知問題

## v2026.2.28
- 適配 4.0 版本貨幣戰爭新增投資環境
- 適配支援介面支援替換隊伍中已有角色 [#900](https://github.com/moesnow/March7thAssistant/pull/900) @g60cBQ
- 最佳化效能和穩定性並修復若干已知問題

## v2026.2.21
- 支援 4.0 版本新增關卡
- 適配 4.0 版本支援新介面 [#882](https://github.com/moesnow/March7thAssistant/pull/882) @g60cBQ
- 適配 4.0 版本委託獎勵新介面
- 適配 4.0 版本飾品提取編隊新介面 [#896](https://github.com/moesnow/March7thAssistant/pull/896) @g60cBQ
- 新增新版本本地化翻譯 [#883](https://github.com/moesnow/March7thAssistant/pull/883) @g60cBQ
- 補充一些遺漏的本地化翻譯 [#868](https://github.com/moesnow/March7thAssistant/pull/868) @loader3229
- 雲遊戲二維碼登入支援訊息推送 [#893](https://github.com/moesnow/March7thAssistant/pull/893) @architect9331
- 修復獲取抽卡記錄時請求出錯
- 修復貨幣戰爭補給階段選擇異常
- 修復培養目標無法正確識別擬造花萼金 [#888](https://github.com/moesnow/March7thAssistant/pull/888) @g60cBQ
- 修復非簡體中文語言修改副本型別後導致清體力出錯 [#881](https://github.com/moesnow/March7thAssistant/pull/881)
- 修復 macOS 通過 docker 執行時 OCR 識別異常 [#891](https://github.com/moesnow/March7thAssistant/issues/891)
- 修復系統睡眠或休眠後迴圈模式未按時執行的問題
- 最佳化效能和穩定性並修復若干已知問題

## v2026.2.9
- 支援中文格式的兌換碼
- 圖形介面支援多語言 [#856](https://github.com/moesnow/March7thAssistant/pull/856) @hohofught
- 新增支援三星光錐自動合成 [#854](https://github.com/moesnow/March7thAssistant/pull/854) @vintcessun
- 修復偶現獲取培養目標副本出錯 [#857](https://github.com/moesnow/March7thAssistant/pull/857) @g60cBQ
- 修正一些本地化翻譯錯誤 @loader3229 @g60cBQ @hohofught
- 最佳化效能和穩定性並修復若干已知問題

## v2026.1.21
- 支援貨幣戰爭領取積分獎勵後自動使用深度沉浸器
- 新增 MeoW 推送支援 [#850](https://github.com/moesnow/March7thAssistant/pull/850) @pboymt
- 最佳化效能和穩定性並修復若干已知問題
- 注意：因為 v2026.1.18 更新存在 bug，需要 [手動下載](https://github.com/moesnow/March7thAssistant/releases/tag/v2026.1.21) 覆蓋更新到新版本！！！
- [若已有 Mirror醬 CDK 可點此處高速下載](https://mirrorchyan.com/zh/download?rid=March7thAssistant&os=&arch=&channel=stable&source=m7a-release)

## v2026.1.19
- 對圖形介面進行了全面升級最佳化
- 新增啟動遊戲前自動檢測並開啟戰鬥二倍速功能
- 原始碼執行適配 macOS/Linux 並支援 [Docker 部署](https://m7a.top/#/assets/docs/Docker)
- 托盤右鍵選單新增設定選項
- 雲遊戲無視窗模式支援二維碼登入
- 雲遊戲排隊增加預計等待時間提示
- 升級 OCR 推理引擎和模型
- 最佳化 “未找到執行檔” 時的報錯資訊 [解決方法](https://m7a.top/#/assets/docs/FAQ)
- 修復培養計劃在沒有足夠資源時執行飾品提取
- 修復部分文字 OCR 識別異常
- 修復托盤區恢復時日誌視窗顯示異常空白
- 修復二維碼過期後無法正確重新整理 [#843](https://github.com/moesnow/March7thAssistant/pull/843) @eloay

## v2025.12.31
- 支援通過米哈遊啟動器自動更新遊戲（“設定→程式”內開啟）
- 定時任務支援新增通過啟動器預下載遊戲
- 現在同一路徑只會啟動一個圖形介面例項
- 修復更多文字 OCR 識別異常 [#828](https://github.com/moesnow/March7thAssistant/pull/828) @loader3229
- 修復雲遊戲不會選擇排隊佇列的問題 [#830](https://github.com/moesnow/March7thAssistant/pull/830) @loader3229
- 修復偶現無法正常切換程式視窗到前臺
- 修復切換主題後從托盤區恢復需要重新載入介面

## v2025.12.26
- 定時執行支援新增多個定時任務和外部程式
- 最佳化沒有找到任何兌換碼時的處理邏輯
- 調整雲遊戲設定項允許的最大排隊時間範圍
- 修復B服登入介面UI變化導致的啟動異常
- 修復部分情況下領取每日實訓獎勵誤報未完成 [#820](https://github.com/moesnow/March7thAssistant/pull/820) @g60cBQ
- 修復培養目標在未能識別副本的情況下仍繼續執行 [#819](https://github.com/moesnow/March7thAssistant/pull/819) @g60cBQ

## v2025.12.21
- 支援大麗花和三月七·冬去煦至 [#813](https://github.com/moesnow/March7thAssistant/pull/813) @loader3229
- 新增成就獎勵領取功能 [#811](https://github.com/moesnow/March7thAssistant/pull/811) @g60cBQ
- 新增自動獲取兌換碼並領取功能
- 恢復觸屏模式功能支援
- 最佳化定時執行任務的觸發邏輯
- 最佳化貨幣戰爭支援未結算對局處理
- 完整包現在內建雲遊戲專用瀏覽器 [#815](https://github.com/moesnow/March7thAssistant/pull/815) @Patrick16262
- 修復迴歸使用者無法正確識別活動頁面
- 修復特定情況下體力計劃錯誤判定無法執行
- 修復啟用培養計劃後副本連續挑戰次數錯誤
- 修復雲·星穹鐵道後臺執行時剪貼簿失效的問題 [#816](https://github.com/moesnow/March7thAssistant/pull/816) @Patrick16262
- 修復使用雲遊戲無法快速啟動鋤大地

## v2025.12.16
- 新增日誌介面並最佳化任務執行方式
- 圖形介面新增觸控滾動支援 [#799](https://github.com/moesnow/March7thAssistant/pull/799) @g60cBQ
- 圖形介面支援最小化到托盤
- 雲遊戲下載使用國內映象源加速 [#792](https://github.com/moesnow/March7thAssistant/pull/792) @Patrick16262
- 最佳化和修復雲遊戲若干問題 [#800](https://github.com/moesnow/March7thAssistant/pull/800) [#804](https://github.com/moesnow/March7thAssistant/pull/804) @Patrick16262
- 最佳化 WebHook 推送支援更多配置項
- 修復自動主題功能未正常執行
- 修復執行差分宇宙積分獎勵時類別選擇錯誤
- 修復語言非中文時日誌介面顯示異常

## v2025.12.13

- 支援體力計劃
- 設定介面最佳化
- 雙倍活動支援讀取培養計劃 [#751](https://github.com/moesnow/March7thAssistant/pull/751) @g60cBQ
- 現在判斷每日實訓完成後會立即領取獎勵
- 飾品提取未配置角色時自動選擇第一個隊伍 [#788](https://github.com/moesnow/March7thAssistant/pull/788) @g60cBQ
- 解鎖幀率和自動修改解析度功能適配國際服
- 配置檔案變化後自動過載圖形介面

## v2025.12.10

- 最佳化和修復貨幣戰爭若干問題
- 副本名稱和隊伍角色支援手動輸入和即時自動補全
- 支援通知級別配置（如僅推送錯誤通知）
- 推送通知前會對截圖進行壓縮減小體積
- 新增 KOOK、WebHook 推送支援
- 新增 Bark 推送加密支援
- 新增自動清理超過 30 天的日誌檔案

## v2025.12.8

- 支援貨幣戰爭
- 修復貨幣戰爭若干異常問題
- 抽卡記錄支援 UIGF 格式匯入和匯出
- 清體力前會傳送至任意錨點 [#760](https://github.com/moesnow/March7thAssistant/pull/760) @Xuan-cc
- 最佳化和修復雲遊戲若干問題 [#763](https://github.com/moesnow/March7thAssistant/pull/763) @Patrick16262
- 任務完成後新增支援關閉顯示器
- 清空抽卡記錄時增加二次確認彈窗
- 修復培養目標擬造花萼副本資訊提取失敗 [#764](https://github.com/moesnow/March7thAssistant/pull/764) @g60cBQ
- 修復任務完成後執行 ps1 指令碼失敗 [#759](https://github.com/moesnow/March7thAssistant/pull/759) @0frostmourne0

## v2025.12.1

- 支援雲·星穹鐵道 [#750](https://github.com/moesnow/March7thAssistant/pull/750)
- 支援根據培養目標動態選擇副本 [#751](https://github.com/moesnow/March7thAssistant/pull/751)
- 每日實訓現在會讀取任務完成情況並調整任務執行 [#753](https://github.com/moesnow/March7thAssistant/pull/753)
- 企業微信機器人推送方式支援傳送圖片 [#742](https://github.com/moesnow/March7thAssistant/pull/742)
- 修復特定情況逐光撿金無法正確選取角色 [#747](https://github.com/moesnow/March7thAssistant/pull/747)
- 修復任務完成後選擇指令碼時發生閃退
- 修復偶現無法正常終止遊戲程序
- 修復UI變化導致差分宇宙和模擬宇宙檢測自動戰鬥異常
- 最佳化完整執行時任務的執行順序
- 最佳化更新程式存在的一些問題
- 最佳化自動登入流程

## v2025.11.11

- 更新“優先執行一次差分宇宙”任務的週期為每兩週一次
- 使用SMTP傳送通知時支援不使用使用者名稱 [#730](https://github.com/moesnow/March7thAssistant/pull/730) [#738](https://github.com/moesnow/March7thAssistant/pull/738)
- 修復 3.7 新周本識別異常 [#728](https://github.com/moesnow/March7thAssistant/pull/728)
- 修復兌換碼入口識別異常 [#734](https://github.com/moesnow/March7thAssistant/pull/734)
- 修復特定條件下支援角色選擇介面點選異常

## v2025.11.6

- 支援 3.7 版本新增關卡和角色 [#725](https://github.com/moesnow/March7thAssistant/pull/725)
- 新增部分副本型別支援連續挑戰
- 重構自動對話工具增加配置選項並修復問題 [#720](https://github.com/moesnow/March7thAssistant/pull/720)
- 常見問題中新增多顯示器相關問題及解決方案
- 修復多賬號登入介面停滯問題 [#723](https://github.com/moesnow/March7thAssistant/pull/723)
- 修復前往模擬宇宙 UI 變化導致的異常
- 修復活動介面 UI 變化導致的異常
- 修復差分宇宙支援 UI 變化導致的異常
- 修復歷戰餘響執行日在設定介面顯示錯誤
- 圖形介面佈局最佳化

## v2025.10.15

- 支援 3.6 版本新增角色
- 最佳化自動登入過程並適配國際服 [#706](https://github.com/moesnow/March7thAssistant/pull/706)
- 支援隊伍中有角色死亡時繼續挑戰副本 [#705](https://github.com/moesnow/March7thAssistant/pull/705)
- 延遲部分超時時間最佳化機械硬碟使用體驗 [#701](https://github.com/moesnow/March7thAssistant/pull/701)
- 新增選項 “成功後暫停程式” 和 “失敗後直接退出” [#704](https://github.com/moesnow/March7thAssistant/pull/704) [#709](https://github.com/moesnow/March7thAssistant/pull/709)
- 修復部分使用者可能會出現的下載異常
- 最佳化下載程式支援自動使用系統代理
- 最佳化重置配置檔案功能的錯誤提示資訊

## v2025.9.25

- 支援 3.6 版本新增關卡和角色
- 最佳化日常“合成材料”的流程，且支援在設定中關閉
- 支援“支援列表”好友名稱留空，則僅查詢選擇的角色
- 修復配置支援角色“星期日”後偶現識別好友名稱異常
- 修復偶現“抽卡記錄”更新資料發生閃退
- 最佳化“在使用者登入時啟動”的選項說明
- 修正多個副本名稱識別錯誤

## v2025.9.10

- 支援 3.5 版本新增關卡和角色 [#687](https://github.com/moesnow/March7thAssistant/pull/687)
- 修正多個副本名稱識別錯誤
- 修復郵箱識別異常

## v2025.8.13

- 支援 3.5 版本新增關卡和角色 [#671](https://github.com/moesnow/March7thAssistant/pull/671)
- 修正多個副本名稱識別錯誤

## v2025.7.20

- 支援 Fate 聯動角色 [#640](https://github.com/moesnow/March7thAssistant/pull/640)
- 抽卡記錄支援聯動躍遷
- 新增支援地圖和躍遷的按鍵修改 [#635](https://github.com/moesnow/March7thAssistant/pull/635)
- “自動對話” 支援 “自動跳過對話” [#639](https://github.com/moesnow/March7thAssistant/pull/639)
- 多賬號管理功能支援清除登錄檔 [#636](https://github.com/moesnow/March7thAssistant/pull/636)
- 修復位面分裂活動導致的錯誤 [#643](https://github.com/moesnow/March7thAssistant/pull/643)
- 修復退出模擬宇宙導致的錯誤
- 修復自動對話不支援選項

## v2025.7.8

- 支援 3.4 版本新增關卡和角色 [#616](https://github.com/moesnow/March7thAssistant/pull/616)
- 修復無法正常進入 “溟簇之形” 副本

## v2025.6.14

- 支援 3.3 版本新增關卡和角色 [#580](https://github.com/moesnow/March7thAssistant/pull/580) [#597](https://github.com/moesnow/March7thAssistant/pull/597)
- 支援將抽卡記錄匯出為 Excel 檔案 [#574](https://github.com/moesnow/March7thAssistant/pull/574)
- 支援修改每輪擬造花萼挑戰次數 [#592](https://github.com/moesnow/March7thAssistant/pull/592)
- 設定頁面的滑塊增加按鈕以便更精細的控制 [#591](https://github.com/moesnow/March7thAssistant/pull/591)
- 修復差分宇宙暫退圖片 [#594](https://github.com/moesnow/March7thAssistant/pull/594)
- 修復抽卡資料存在異常時無法正常匯出 Excel
- 修復部分選項導致圖形介面閃退
- 修復 Gotify 推送異常
- 模擬宇宙（Auto_Simulated_Universe）v8.04
- 模擬宇宙支援通過 Mirror醬 進行更新

## v2025.4.18

- 適配二週年活動圖示
- 支援遐蝶 [#548](https://github.com/moesnow/March7thAssistant/pull/548)
- 支援配置從周幾後開始執行歷戰餘響（周本） [#479](https://github.com/moesnow/March7thAssistant/pull/479)
- 當遺器數量達到上限時，將會先執行分解四星遺器 [#524](https://github.com/moesnow/March7thAssistant/pull/524)
- OneBot 支援同時傳送私聊訊息和群訊息 [#540](https://github.com/moesnow/March7thAssistant/pull/540)
- 鋤大地增加翁法洛斯優先順序設定項 [#547](https://github.com/moesnow/March7thAssistant/pull/547)
- 最佳化 Mirror醬 使用體驗，增加CDK過期等錯誤提示
- 修復 飛書、Gotify、OneBot 推送 [#520](https://github.com/moesnow/March7thAssistant/pull/520) [#517](https://github.com/moesnow/March7thAssistant/pull/517)
- 修復未完成全部日常任務時可能無法正確領取獎勵
- 修復系統不支援自動主題時導致的閃退 [#525](https://github.com/moesnow/March7thAssistant/pull/525)
- 修復定時任務時間讀取本地區域設定導致的閃退 [#512](https://github.com/moesnow/March7thAssistant/pull/512)

## v2025.3.7

- 模擬宇宙（Auto_Simulated_Universe）適配新版本差分宇宙
- 支援 3.1 版本新增關卡和角色 [#486](https://github.com/moesnow/March7thAssistant/pull/486)
- 支援任務完成後執行指定程式或指令碼 [#453](https://github.com/moesnow/March7thAssistant/pull/453)
- 支援每週優先執行一次差分宇宙（設定-宇宙）
- 接入 Mirror醬 第三方應用分發平臺（關於 → 更新源）
- 修復設定培養目標後部分副本異常
- 修復無法進入經典模擬宇宙介面
- 修復無法正常合成消耗品 [#482](https://github.com/moesnow/March7thAssistant/issues/482)
- 觸屏模式暫不可用 [#487](https://github.com/moesnow/March7thAssistant/issues/487)

## v2025.1.20

- 支援 3.0 版本新增關卡和角色 [#442](https://github.com/moesnow/March7thAssistant/pull/442)
- 支援 “Matrix” 推送方式 [#440](https://github.com/moesnow/March7thAssistant/pull/440)
- 修改開拓力上限至300 [#447](https://github.com/moesnow/March7thAssistant/pull/447)
- 修復無法識別沉浸器數量 [#441](https://github.com/moesnow/March7thAssistant/issues/441)
- 修復無法更新抽卡記錄
- 部分程式碼規範性最佳化 [#443](https://github.com/moesnow/March7thAssistant/pull/443)

## v2024.12.18

### 更新
- "啟用位面分裂"開啟後，存在雙倍次數時體力優先「飾品提取」
- 支援在圖形介面中開關所有的推送方式，並修改對應的配置項
- 優化了“解鎖幀率”和“觸屏模式”的報錯提示（需要將遊戲影像質量修改為自定義）
- “啟用自動戰鬥檢測”開啟後，會在啟動遊戲前嘗試檢查並修改對應的登錄檔值

## v2024.12.12

### 更新
- 支援 “觸屏模式（雲遊戲移動端 UI）” 啟動遊戲（工具箱）
- “領取沉浸獎勵” 選項更改為 “領取沉浸獎勵/執行飾品提取”（領取積分獎勵後將自動執行飾品提取）
- 修復更換新桌布 “願今夜無夢” 後無法進入郵箱
- 修復無法識別並跳過末日幻影快速挑戰提示框 [#406](https://github.com/moesnow/March7thAssistant/issues/406) 

## v2.7.0

### 新功能
- 支援 “星期日” 、 “靈砂”
- 支援末日幻影 [#397](https://github.com/moesnow/March7thAssistant/pull/397) 
- 支援開機後自動執行（設定—雜項）
- 迴圈模式每次啟動前會重新載入配置檔案
- 增加 “在多顯示器上進行截圖” 選項（設定—雜項） [#392](https://github.com/moesnow/March7thAssistant/pull/392) 
- 支援自動獲取通過米哈遊啟動器安裝遊戲的路徑
- 最佳化主程式缺失後的報錯資訊

### 修復
- “日常任務” 會在每次啟動時被錯誤清空
- “自動對話” 狀態不會變化和速度過慢
- 降低角色頭像匹配閾值 [#356](https://github.com/moesnow/March7thAssistant/issues/356)

## v2.6.3

### 新功能
- 支援 2.6 版本新增關卡和角色（亂破）
- “副本名稱” 配置項支援手動輸入
- 陣亡導致挑戰失敗後支援自動重試 [#385](https://github.com/moesnow/March7thAssistant/pull/385)
- 支援自動批次使用兌換碼（工具箱）
- “抽卡記錄” 支援 “更新完整資料”（用於修復錯誤的抽卡資料）
- 迴圈模式支援 “根據開拓力”（原有模式） 和 “定時任務”（指定時間）
- 支援 “Server醬3” 推送方式 [#377](https://github.com/moesnow/March7thAssistant/pull/377)

### 修復
- 更換抽卡記錄 API
- 手動修改配置檔案會被圖形介面覆蓋 [#341](https://github.com/moesnow/March7thAssistant/issues/341) [#379](https://github.com/moesnow/March7thAssistant/issues/379)
- 遊戲視窗位於多顯示器副屏時截圖內容全黑或座標偏移 [#378](https://github.com/moesnow/March7thAssistant/pull/378) [#384](https://github.com/moesnow/March7thAssistant/pull/384)
- 暗黑主題下首次啟動程式後賬號列表背景色異常
- 存在“花藏繁生”活動但未啟用的情況下進入死迴圈

## v2.5.4

### 新功能
- 支援 2.5 版本新增關卡
- 支援功能重做（支援指定好友的指定角色且支援飾品提取使用，需重新配置）
- 支援 “翡翠” 、 “椒丘” 、“飛霄” 、 “貊澤”
- 支援B服啟動後自動點選 “登入” [#321](https://github.com/moesnow/March7thAssistant/discussions/321)
- “任務完成後” 新增 “重啟” 選項

### 修復
- 部分文字 OCR 識別異常
- 自動登入檢測異常 [#336](https://github.com/moesnow/March7thAssistant/issues/336)
- 支援功能在高分屏下異常 [#329](https://github.com/moesnow/March7thAssistant/issues/329)
- 修復擬造花萼（赤）錯行 [#328](https://github.com/moesnow/March7thAssistant/issues/328)
- 延長逐光撿金等待場景載入的時間 [#322](https://github.com/moesnow/March7thAssistant/issues/322)
- 最佳化飾品提取開始挑戰的邏輯 [#325](https://github.com/moesnow/March7thAssistant/issues/325)
- 最佳化 “啟動失敗” 的報錯提示

## v2.4.0

### 新功能
- 支援差分宇宙和飾品提取
- 支援 “智識之蕾•匹諾康尼大劇院” 關卡
- 支援 “雲璃” 、 “三月七（虛數）” 、 “開拓者（虛數）”
- 飛書 支援傳送截圖 [#310](https://github.com/moesnow/March7thAssistant/pull/310)

### 修復
- 新版材料合成頁面卡住的問題 [#231](https://github.com/moesnow/March7thAssistant/issues/231)

## v2.3.0

### 新功能
- 適配模擬宇宙新入口（需先解鎖差分宇宙）
- 支援 2.3 版本新增關卡 [#277](https://github.com/moesnow/March7thAssistant/pull/277)
- 支援B服 [#269](https://github.com/moesnow/March7thAssistant/pull/269)
- 支援國際服賬號操作 [#268](https://github.com/moesnow/March7thAssistant/pull/268)
- 支援逐光撿金和支援角色選擇 “流螢”
- 支援判斷米哈遊啟動器預設安裝路徑

### 修復
- 支援位於城市沙盤時正確進入地圖介面
- 混沌回憶重新整理後的彈窗有機率導致失敗
- PAC錯誤 [#276](https://github.com/moesnow/March7thAssistant/pull/276)

## v2.2.0

### 新功能
- 支援 2.2 版本新增關卡
- 支援逐光撿金和支援角色選擇 “砂金” 和 “知更鳥”
- 支援在設定配置模擬宇宙的命途和難度 [#223](https://github.com/moesnow/March7thAssistant/pull/223)
- 支援在設定配置鋤大地的購買選項 [#238](https://github.com/moesnow/March7thAssistant/pull/238)
- 設定內新增多賬戶管理功能 [#224](https://github.com/moesnow/March7thAssistant/pull/224)
- 支援登入過期時嘗試自動登入 [#237](https://github.com/moesnow/March7thAssistant/pull/237)
- 預設將模板圖片快取到記憶體中 [#244](https://github.com/moesnow/March7thAssistant/pull/244)
- 抽卡記錄新增 “清空” 按鈕
- 適配支援角色介面的新樣式

### 修復
- 無法切換到 “漫遊簽證” 和 “委託” 介面 [#247](https://github.com/moesnow/March7thAssistant/pull/247)
- 最新一期虛構敘事中部分角色開怪失敗 [#242](https://github.com/moesnow/March7thAssistant/pull/242)
- 無法領取 “支援” 和 “巡星之禮” 獎勵
- 特殊情況下抽卡記錄無法正常顯示和閃退

## v2.1.1

### 新功能
- 自動對話適配手柄介面 [#208](https://github.com/moesnow/March7thAssistant/pull/208)
- Telegram 推送方式支援配置代理或使用PAC [#219](https://github.com/moesnow/March7thAssistant/pull/219) [#222](https://github.com/moesnow/March7thAssistant/pull/222)
- 郵件推送方式支援 outlook [#220](https://github.com/moesnow/March7thAssistant/pull/220)

### 修復
- 原始碼執行鋤大地 [#211](https://github.com/moesnow/March7thAssistant/pull/211)
- 部分文字 OCR 識別異常

## v2.1.0

### 新功能
- 支援2.1新增副本和活動
- 委託獎勵更改為一鍵領取
- “擬造花萼（赤）”改為通過地點進行查詢
- 簽到活動開關合並
- 支援逐光撿金和支援角色選擇 “黃泉”和“加拉赫”

### 修復
- 紅點會導致逐光撿金判斷第二間失敗
- 合成任務因介面變化而無法完成
- “擬造花萼（赤）”向後相容

## v2.0.7

### 新功能
- 支援自定義訊息推送格式
- 混沌回憶檢測到角色陣亡自動重試
- 最佳化部分執行邏輯
- 完整執行結束推送剩餘開拓力和預計恢復時間（未開啟迴圈時） [#197](https://github.com/moesnow/March7thAssistant/pull/197)

### 修復
- 手機選單點選圖示異常

## v2.0.6

### 新功能
- 支援自定義每日合成沉浸器的個數 [#165](https://github.com/moesnow/March7thAssistant/pull/165)
- 新增快捷檢視日誌按鈕 [#150](https://github.com/moesnow/March7thAssistant/pull/150)
- 在 “完整執行” 清體力前增加一次 “委託獎勵檢測” [#171](https://github.com/moesnow/March7thAssistant/pull/171)

### 修復
- 降低查詢副本時的滾動速度
- 部分使用者報錯 “'cmd' 不是內部或外部命令...” 導致無法啟動遊戲
- 部分解析度全屏狀態判斷異常 [#183](https://github.com/moesnow/March7thAssistant/pull/183)

### 其他
- 主頁點選模擬宇宙快速啟動現在也會領取每週獎勵
- 移除設定內鋤大地和模擬宇宙更新等按鈕（請改從主頁執行相應功能）

## v2.0.5

### 新功能
- “任務完成後” 新增 “登出” 選項
- 工具箱新增幀率解鎖 [#161](https://github.com/moesnow/March7thAssistant/pull/161)
- “啟用自動修改解析度” 選項更改為 “啟用自動修改解析度並關閉自動 HDR” [#156](https://github.com/moesnow/March7thAssistant/pull/156)
- 新增 [OneBot](https://onebot.dev) 推送方式（QQ 機器人）
- 企業微信應用推送方式支援傳送圖片

### 修復
- 部分情況下解鎖幀率失敗
- 部分情況下無法正常傳送 gotify 通知
- 任務追蹤圖示導致地圖介面無法識別
- 多個紅點導致模擬宇宙領取每週獎勵失敗
- 快速解鎖教學動畫導致虛構敘事異常
- 主頁三月七背景在高縮放率下模糊的問題
- 某啟動器修改解析度登錄檔項後會導致登錄檔讀取錯誤

## v2.0.4

### 新功能
- 抽卡記錄匯出與簡單分析（支援 [SRGF](https://uigf.org/zh/standards/srgf.html) 資料格式匯入和匯出）
- 支援逐光撿金和支援角色選擇 “花火”

### 修復
- 特殊情況會導致下載失敗

## v2.0.3

### 新功能
- 支援所有手機桌布
- “自動劇情” 更名 “自動對話”
- 副本名稱新增 “無（跳過）” 選項
- 支援大於等於 1920*1080 的 16:9 解析度（實驗性功能）

### 修復
- 地圖介面判斷失敗
- “自動修改解析度” 失效
- 關閉 “啟用自動修改解析度” 選項會導致無法啟動遊戲

## v2.0.2

### 新功能
- 配隊介面最佳化
- 主頁部分模組支援多選項（鋤大地、模擬宇宙、逐光撿金）
- 支援重置鋤大地和模擬宇宙的配置檔案
- 新增 “遊戲重新整理時間”、“啟用自動修改解析度”、“啟用自動配置遊戲路徑” 選項
- 部分介面支援斷網重連

### 修復
- 支援識別3D地圖介面
- 適配混沌回憶重新整理後首次進入的新彈窗

## v2.0.1

### 新功能
- 新增遺器副本完成後“自動分解四星及以下遺器”功能（預設關閉）
- 新增“自動劇情”功能（側欄工具箱內開啟）
- 新增“啟動遊戲”按鈕（你可以將小助手當作啟動器來用了）
- 支援自動修改解析度，並在啟動遊戲後恢復原解析度
- 支援自定義推送方式 [#136](https://github.com/moesnow/March7thAssistant/pull/136)

### 修復
- 更新程式覆蓋失敗
- 異常狀態下歷戰餘響不會打滿3次
- 路徑中含有空格導致更新會跳轉到瀏覽器
- 更新程式會錯誤刪除 Fhoe-Rail\map 目錄（遇到此問題手動點一次單獨更新即可）

## v2.0.0

### 新功能
- 支援 2.0 版本新增關卡
- 支援 “限時提前解鎖” 關卡
- 支援選擇 “擬造花萼（金）偏好地區”
- 支援忘卻之庭和支援角色選擇 “真理醫生”、“黑天鵝”、“米沙”

### 修復
- 部分裝置 “焦炙之形” 關卡 OCR 識別異常
- 降低 “擬造花萼（赤）” 閾值要求
- “使用1次「萬能合成機」” 合成材料更改為 “微光原核”
- 版本更新後切換到 “回憶” 異常
- 版本更新後切換到 “逐光撿金” 異常
- 簽到活動讀取圖片失敗

## v1.7.7

### 新功能
- SMTP 支援傳送截圖 [#114](https://github.com/moesnow/March7thAssistant/pull/114)
- 支援 gotify 推送方式 [#112](https://github.com/moesnow/March7thAssistant/pull/112)
- 新增“啟用使用支援角色”選項（預設開啟） [#121](https://github.com/moesnow/March7thAssistant/issues/121)
- 修改“指定好友的支援角色”說明（填寫使用者名稱和UID都是支援的）

### 修復
- 遠端桌面多開會錯誤終止其他使用者的遊戲程序 [#113](https://github.com/moesnow/March7thAssistant/pull/113) [#35](https://github.com/moesnow/March7thAssistant/issues/35)
- 部分文字 OCR 識別異常（如 RapidOCR 的擬造花萼相關問題）
- 路徑中含有英文括號導致解壓失敗
- 模擬宇宙完成後無法正常領取獎勵

## v1.7.6

### 新功能
- 支援活動花藏繁生、異器盈界、位面分裂（預設關閉）

## v1.7.5

### 新功能
- 支援虛構敘事（預設關卡範圍 3-4）

## v1.7.4

### 新功能
- 支援更新時下載完整包（預設開啟，設定→關於）
- 支援加入預覽版更新渠道（設定→關於）
- 更新時支援呼叫 aria2 進行多執行緒下載（速度更快同時減少了下載中斷的情況）
- 更新時不再使用系統臨時目錄（方便新增防毒軟體白名單 [#86](https://github.com/moesnow/March7thAssistant/discussions/86#discussioncomment-7966897)）

### 修復
- 重複挑戰副本執行異常

## v1.7.3

### 新功能
- 支援忘卻之庭和支援角色選擇“銀枝”
- 支援關閉“啟用自動戰鬥檢測”（設定→按鍵）
- “自動戰鬥檢測”時間更改為無限制（臨時修復 [#96](https://github.com/moesnow/March7thAssistant/pull/96)）

### 修復
- 忘卻之庭交換隊伍後未交換秘技釋放順序
- 忘卻之庭挑戰失敗後會嘗試挑戰下一層

## v1.7.2

### 新功能
- 支援關閉每日實訓（可搭配每天一次模擬宇宙來完成500活躍度）
- 支援新曆戰餘響「蛀星的舊靨」
- 支援忘卻之庭和支援角色選擇“阮·梅”

### 修復
- 傳送忘卻之庭小機率錯誤點選成信用點圖示 [#91](https://github.com/moesnow/March7thAssistant/pull/91)

## v1.7.1


### 修復
- 鋤大地和模擬宇宙執行異常

## v1.7.0

### 新功能
- 適配每日實訓新任務
- 適配混沌回憶新介面（首次通關7層後需要手動完成教學動畫）
- 混沌回憶選角色介面支援滾動查詢
- 混沌回憶挑戰失敗後自動交換隊伍
- 混沌回憶預設關卡範圍更改為 7-12
- 支援的隊伍編號更改為 3-7
- 支援忘卻之庭和支援角色選擇“寒鴉”和“雪衣”
- 釘釘推送預設配置新增 secret 引數

### 修復
- 混沌回憶完成後領取獎勵失敗

## v1.6.9

### 新功能
- 適配混沌回憶1-5層更改為單個BOSS

### 修復
- 滾動後缺少延遲導致部分介面識別位置產生偏移（再一次）
- 移除部分測試程式碼

## v1.6.8


### 修復
- 模擬宇宙執行頻率配置名錯誤

## v1.6.7

### 新功能
- 支援開拓力優先合成沉浸器（預設關閉）
- 模擬宇宙支援修改執行頻率（預設每週一次）

### 修復
- 滾動後缺少延遲導致部分介面識別位置產生偏移

## v1.6.6

### 新功能
- 支援單獨執行“每日實訓”和“清體力”任務
- 更新 Fhoe-Rail 前會自動刪除舊的 map 資料夾

### 修復
- 自動儲存陣容導致“回憶”和“混沌回憶”無法正常執行
- 部分含生僻字的副本名稱小機率識別錯誤

## v1.6.5

### 新功能
- 支援使用整合模式執行模擬宇宙（預設）
- 支援忘卻之庭和支援角色選擇“託帕&賬賬”、“桂乃芬”和“藿藿”
- 新增副本“幽府之形”和“幽冥之徑”
- 支援擬造花萼體力小於60的情況 [#31](https://github.com/moesnow/March7thAssistant/pull/31)
- 支援從"開始選單"的快捷方式獲取遊戲路徑 [#29](https://github.com/moesnow/March7thAssistant/pull/29)

### 修復
- 自動從啟動器獲取遊戲路徑
- “使用消耗品”選中失敗後重試邏輯錯誤 [#41](https://github.com/moesnow/March7thAssistant/pull/41)

## v1.6.4

### 新功能
- 支援自定義模擬宇宙每週執行次數
- 支援完成“通關「模擬宇宙」（任意世界）的1個區域”
- 增加模擬宇宙完整性檢測 [#27](https://github.com/moesnow/March7thAssistant/pull/27)
- 支援“開拓者（穹）•毀滅”和“開拓者（穹）•存護” [#26](https://github.com/moesnow/March7thAssistant/pull/26)

### 修復
- 修復“遊戲退出失敗”的問題（回退實驗性改動）

## v1.6.3

### 新功能
- 支援通過“姬子試用”完成部分每日實訓（實驗性）
- 支援通過“回憶一”完成部分每日實訓（實驗性）
- Python 3.12.0 強力驅動
- 適配 Fhoe-Rail 的最新改動

### 修復
- “超時時間”修改為小數會導致圖形介面啟動崩潰
- 無法領取巡光之禮和巡星之禮最後一天的獎勵
### 其他
- 優化了現有功能的穩定性
- 現在只會停止當前使用者下的遊戲程序（實驗性）

## v1.6.2

### 新功能
- 支援使用“後備開拓力”和“燃料”
- 支援領取活動“巡光之禮”獎勵
- go-cqhttp 支援傳送截圖 [#21](https://github.com/moesnow/March7thAssistant/pull/21)

### 修復
- 有極小機率將開拓力識別成“米”字
### 其他
- 移除 power_total、dispatch_count、ocr_path 配置項
- 使用消耗品前會先篩選類別避免背包物品太多
- 升級 [PaddleOCR-json_v.1.3.1](https://github.com/hiroi-sora/PaddleOCR-json/releases/tag/v1.3.1)，相容 Win7 x64
- 支援 [RapidOCR-json_v0.2.0](https://github.com/hiroi-sora/RapidOCR-json/releases/download/v0.2.0/RapidOCR-json_v0.2.0.7z)，相容沒有 AVX 指令集的 CPU（自動判斷）

## v1.6.1

### 新功能
- 預設“副本名稱”（包含解釋）
- 支援“鏡流”和“開拓者（星）•毀滅”
- 支援領取活動“巡星之禮”獎勵
- 支援識別“開啟無名勳禮”介面

### 修復
- PushPlus推送 [#14](https://github.com/moesnow/March7thAssistant/pull/14)
### 其他
- 支援判斷手機桌布狀態
- 支援判斷是否購買了“無名客的榮勳”
- 配置隊伍改為從手機介面進入而不是按鍵

## v1.6.0

### 新功能
- 完成混沌回憶後自動領取星瓊獎勵
- 支援使用整合模式執行鋤大地（預設）
- 圖形介面新增測試訊息推送的功能
- 補全了大部分推送方式所需的配置項（推薦Bark、Server醬、郵箱Smtp）
- 支援從官方啟動器獲取遊戲路徑 [#10](https://github.com/moesnow/March7thAssistant/pull/10)

### 修復
- Windows終端高版本提示 “錯誤 2147942402 (0x80070002)” [#12](https://github.com/moesnow/March7thAssistant/pull/12)
- 低配置電腦檢測委託狀態偶爾異常
- 優化了 “發生錯誤: None” 的錯誤提示
- 開啟系統設定 “顯示強調色” 導致圖形介面顯示異常 [#11](https://github.com/moesnow/March7thAssistant/pull/11)
### 其他
- 使用多執行緒大大縮短了圖形介面的載入時間 [#11](https://github.com/moesnow/March7thAssistant/pull/11)
- 最佳化Python版本檢測和依賴安裝
- 內建“使用教程”，網頁版效果更佳

## v1.5.0

### 新功能
- 優化了“副本名稱”、“今日實訓”在圖形介面的顯示方式
- 嘗試支援國際服啟動介面（簡體中文）
- 合併 “退出遊戲”、“自動關機” 等功能為 “任務完成後”，預設 “無”
- 迴圈執行4點啟動現在會隨機延遲0-10分鐘執行

### 修復
- 更新時不會自動關閉圖形介面（檔案佔用導致更新失敗）
- 工作目錄不正確無法執行（常見於使用任務計劃程式）
### 其他
- 自動測速並選擇最快的映象源
- 現在“超時”功能可以正確強制停止“鋤大地”、“模擬宇宙”子任務
- 優先使用 Windows Terminal 而不是 conhost
- 棄用 “python_path”、“pip_mirror”、“github_mirror” 等設定項

## v1.4.2

### 新功能
- 內建 [Fhoe-Rail](https://github.com/linruowuyin/Fhoe-Rail) 自動鋤大地專案，支援在設定介面單獨更新，歡迎給作者點個 Star
- 調整了目錄結構，推薦手動進行本次更新，自動更新不會移除不再使用的檔案

## v1.4.1.1


### 修復
- 偶爾無法正常領取月卡
- 從環境變數自動獲取Python路徑失敗
- pushplus推送問題（再一次）

## v1.4.1

### 新功能
- 支援忘卻之庭和支援角色選擇“符玄”和“玲可”
- 增加選項用於開關實訓“完成1次「忘卻之庭」”（預設關閉）
- 支援任務完成後播放聲音提示（預設關閉）
- 支援Windows原生通知（預設開啟）
- 最佳化部分錯誤提示

### 修復
- 鋤大地原版啟動報錯
- pushplus推送問題

## v1.4.0

### 新功能
- 支援任務完成後自動關機（預設關閉）
- 圖形介面導航欄最佳化
- 圖形介面支援深色模式

### 修復
- 延長了點選傳送副本後的等待時間

## v1.3.5

### 新功能
- 支援圖形介面中修改秘技按鍵 [#4](https://github.com/moesnow/March7thAssistant/pull/4)
- 支援圖形介面中匯入配置檔案 [#4](https://github.com/moesnow/March7thAssistant/pull/4)
- 支援使用指定好友的支援角色 [#5](https://github.com/moesnow/March7thAssistant/pull/5)
- 下載過程支援顯示進度條

### 修復
- 更換手機桌布，導致委託檢測失敗

## v1.3.4.2

### 新功能
- 配置檔案中新增修改秘技按鍵 [#3](https://github.com/moesnow/March7thAssistant/pull/3)

### 修復
- 位面分裂活動橫幅導致無法自動進入黑塔辦公室
- 在圖形介面中隱藏“副本所需開拓力”設定項避免誤修改
- 嘗試解決卡在日常任務“完成1次「忘卻之庭」”的問題
- 嘗試解決自動戰鬥未自動開啟的問題

## v1.3.4.1


### 修復
- 修改 powershell 命令改用 cmd 執行
- 自動安裝 Python 的一些問題，現在可以正常安裝（實驗性）

## v1.3.4

### 新功能
- 支援忘卻之庭和支援角色選擇 “丹恆•飲月”
- 支援在設定中開啟模擬宇宙和鋤大地的原版圖形介面（用於設定命途等）
- 支援自動下載安裝 Python、PaddleOCR-json （實驗性）
- 最佳化三月七小助手和模擬宇宙的更新功能（實驗性）

### 修復
- 非4K解析度下視窗運行遊戲導致功能異常

## v1.3.3.1

### 新功能
- 支援在遊戲啟動後自動檢測並儲存遊戲路徑
- 更新常見問題（FQA）

## v1.3.3

### 新功能
- 支援設定是否領取無名勳禮獎勵（預設關閉）
- 添加了更多的錯誤檢測
- 更新常見問題（FQA）

## v1.3.2

### 新功能
- 支援自動開啟“自動戰鬥”
- 支援識別鋤大地和模擬宇宙執行狀態
- 支援識別遊戲更新所導致的需要重啟
- 支援在官方啟動器開啟的情況下啟動遊戲
- 鋤大地和模擬宇宙的指令碼遇到錯誤現在會立即終止

### 修復
- 執行任務後且圖形介面未關閉，修改配置會導致時間和日常狀態被覆蓋
- 啟動遊戲後未處於主介面判定啟動失敗（現支援任意已知介面）

## v1.3.1

### 新功能
- 支援模擬宇宙“領取沉浸獎勵”，在設定中開啟，預設關閉
- 支援單獨更新模擬宇宙版本（實驗性）
- 圖形介面支援自動更新版本（實驗性）
- 圖形介面支援手動檢測更新
- 圖形介面增加“更新日誌”、“常見問題”等子頁面

### 修復
- 最佳化模擬宇宙完成後的通知截圖

## v1.3.0.2

### 新功能
- 恢復 v1.3.0 中移除的使用支援角色（borrow_character_enable）選項
- 副本名稱設定為"無"代表即使有對應的實訓任務也不會去完成

### 修復
- v1.3.0 混沌回憶星數檢測異常

## v1.3.0.1


### 修復
- v1.3.0 通過圖形介面生成的配置檔案不正確

## v1.3.0

### 新功能
- 支援識別每日實訓內容並嘗試完成，而不是全部做一遍 [點選檢視支援任務](https://github.com/moesnow/March7thAssistant#%E6%AF%8F%E6%97%A5%E5%AE%9E%E8%AE%AD)
- 新增選項每週優先完成三次「歷戰餘響」（預設關閉）
- 副本名稱（instance_names）更改為根據副本型別單獨設定，同時也會用於“完成1次xxx”的實訓任務中
- 移除“使用支援角色”、“強制使用支援角色”、“啟用每日拍照”和“啟用每日合成/使用 材料/消耗品”配置選項
- 每週模擬宇宙執行前先檢查一遍可領取的獎勵

### 修復
- 嘗試解決低機率下識別副本名稱失敗
- 徹底解決每日實訓是否全部完成檢測不可信

## v1.2.6

### 新功能
- 支援更多副本型別：侵蝕隧洞、凝滯虛影、擬造花萼（金）、擬造花萼（赤）
- 設定中的捕獲截圖功能支援OCR識別文字，可用於複製副本名稱

## v1.2.5

### 新功能
- 內建鋤大地命令


### 修復
- 開拓力偶爾識別成“1240”而不是“/240”
- 每日實訓是否全部完成檢測失敗

## v1.2.4

### 新功能
- 圖形介面支援顯示更新日誌
- 更新模擬宇宙 [Auto_Simulated_Universe  v5.30](https://github.com/CHNZYX/Auto_Simulated_Universe/tree/f17c5db33a42d7f6e6204cb3e6e83ec2fd208e5e)


### 修復
- 1.3版本的各種UI變化導致的異常

## v1.2.3

### 新功能
- 混沌回憶支援檢測每關星數
- 副本名稱支援簡寫，例如【睿治之徑】


### 修復
- 偶爾點選速度過快導致領取實訓獎勵失敗
- 滑鼠位於螢幕左上角觸發安全策略導致點選失效
- 偶爾介面切換速度太慢導致消耗品識別點選位置偏移
- 檢測無名勳禮獎勵模板圖片錯誤
- 降低部分閾值要求，提高操作成功率
- 移除部分多餘的介面檢測，提高速度

## v1.2.2

### Features
- feat: add Bailu and Kafka
適配白露和卡芙卡
- feat: forgottenhall support melee character
混沌回憶支援近戰角色開怪
- feat: add take_screenshot to gui
圖形介面設定中新增捕獲截圖功能
- feat: add check update to gui
圖形介面啟動時檢測更新
- feat: add tip when start

### Fixes
- fix: use consumables when repeat
消耗品效果未過期導致無法使用
- fix: check_update option not available
更新檢測開關不可用
- fix: avoid trailblaze_power overflow
模擬宇宙前後清一次體力避免溢位
- fix: space cause text ocr fail
偶爾會識別出空格導致判斷文字失敗
- fix: exit function

## v1.2.1

### Features
- feat: auto change team
在打副本和鋤大地前可以自動切換隊伍
- feat: add submodule Auto_Simulated_Universe
新增模擬宇宙子模組

### Fixes
- fix: switch window problem
遊戲視窗偶爾無法切換到前臺
- fix: same borrow character
支援角色和原隊伍角色相同

## v1.2.0

### Features
- feat: graphical user interface
增加圖形使用者介面
