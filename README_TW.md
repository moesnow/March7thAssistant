<div align="center">
  <h1 align="center">
    <img src="https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/assets/readme-avatar/current.png" width="200" alt="March7thAssistant">
    <br/>
    March7thAssistant
  </h1>
  <a href="https://trendshift.io/repositories/3892" target="_blank"><img src="https://trendshift.io/api/badge/repositories/3892" alt="moesnow%2FMarch7thAssistant | Trendshift" style="width: 200px; height: 46px;" width="250" height="46"/></a>
</div>

<br/>

<div align="center">
🌟 點一下右上角的 Star，GitHub 首頁就能收到軟體更新通知了。
</div>

<div align="center">
    <img src="assets/screenshot/star.gif" alt="Star" width="186" height="60">
</div>

<br/>

<div align="center">

[简体中文](./README.md) | **繁體中文** | [English](./README_EN.md) | [日本語](./README_JA.md) | [한국어](./README_KR.md)

**此文件由 AI 根據簡體中文版翻譯。最後更新：2026-09-24。如有差異，請以簡體中文版為準。**

**遊戲內語言目前僅支援簡體中文。**

快速上手，請訪問：[使用教程](https://m7a.top/docs/#/assets/docs/Tutorial_zh_TW)

安卓手機使用者，請看：[安卓版使用教程](https://m7a.top/docs/#/assets/docs/Android_zh_TW)

遇到問題，請先查看：[FAQ](https://m7a.top/docs/#/assets/docs/FAQ_zh_TW)

</div>

## 功能簡介

- **日常**：清體力、每日實訓、領取獎勵、委託、鋤大地
- **周常**：歷戰餘響、模擬宇宙、差分宇宙、貨幣戰爭、混沌回憶、虛構敘事、末日幻影
- **雲·星穹鐵道**：支援背景執行、無視窗執行與 [Docker](https://m7a.top/docs/#/assets/docs/Docker) 執行
- **安卓版**：直接安裝在手機上，支援**免授權「網頁版」**（App 內開啟官服雲·星穹鐵道網頁版，不用 Shizuku / Root）與**背景虛擬螢幕**兩種方式，支援日常、每日實訓與清體力，詳見 [安卓版使用教程](https://m7a.top/docs/#/assets/docs/Android_zh_TW)
- **macOS 版**：Apple 晶片的 Mac 直接安裝，可以使用雲·星穹鐵道（系統內建 WebKit，不用另裝瀏覽器）、PlayCover 或透過 ADB 連線的安卓裝置執行，支援應用程式內自動更新，詳見 [使用教程](https://m7a.top/docs/#/assets/docs/Tutorial_zh_TW?id=macos)
- **多帳號輪流**：Windows 本地客戶端可以新增多個帳號，依序輪流完成任務；國服官服直接在遊戲登入框裡換號，定時計劃和 `m7a.exe --account` 也能依帳號執行，詳見 [功能與設定詳解](https://m7a.top/docs/#/assets/docs/Reference_zh_TW?id=賬號與多賬號輪流)
- **抽卡記錄導出**：支援 [UIGF](https://uigf.org/zh/standards/uigf.html) / [SRGF](https://uigf.org/zh/standards/srgf.html) 標準
- **工具箱**：自動對話、解鎖幀率、兌換碼、觸控模式
- 每日實訓等任務的完成情況支援 **訊息推送**
- 任務刷新或體力恢復到指定值後支援 **自動啟動**
- 任務完成後支援 **聲音提示、自動關閉遊戲或關機等**

詳情見圖形介面設定或 [配置文件](assets/config/config.example.yaml)｜QQ群 [點擊跳轉](https://qm.qq.com/q/C3IryUWCQw)｜TG群 [點擊跳轉](https://t.me/+ZgH5zpvFS8o0NGI1)｜哔哩哔哩 [點擊跳轉](https://space.bilibili.com/3706960664857075)

## 介面展示

![README](https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/assets/readme-avatar/desktop.png)

![安卓版](https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/assets/readme-avatar/android.png)

## 注意事項

- 遇到錯誤請在 [Issue](https://github.com/moesnow/March7thAssistant/issues) 反饋，提問討論可以在 [Discussions](https://github.com/moesnow/March7thAssistant/discussions)，群聊隨緣看。
- 歡迎 [PR](https://github.com/moesnow/March7thAssistant/pulls)，提交前請先閱讀 [貢獻指南](CONTRIBUTING.md)。

## 下載安裝

Windows 使用者請前往 [Releases](https://github.com/moesnow/March7thAssistant/releases/latest) 下載後解壓，雙擊三月七圖示的 `March7th Launcher.exe` 打開圖形介面。

macOS（Apple Silicon，M 系列晶片，macOS 15 及以上）請在同一頁面下載 `March7thAssistant_full_macos_arm64.dmg`，打開後將「三月七小助手」（磁碟檔名 `March7th Assistant.app`）拖入「應用程式（Applications）」即可使用。本專案未經過蘋果公證，首次開啟如遇到「已損壞，無法打開」或「無法驗證開發者」等安全提示，請參考 [使用教程](https://m7a.top/docs/#/assets/docs/Tutorial_zh_TW?id=macos) 或 [FAQ](https://m7a.top/docs/#/assets/docs/FAQ_zh_TW) 清除單一應用程式隔離標記或放行。

安卓手機請在同一頁面下載 `March7thAssistant_full_android.apk` 安裝，打開後可直接選免授權的「網頁版」登入官服雲·星穹鐵道，或依照 App 內的權限引導完成 Shizuku / Root 授權使用背景虛擬螢幕，詳見 [安卓版使用教程](https://m7a.top/docs/#/assets/docs/Android_zh_TW)。

## 原始碼執行

如果你是完全不懂的小白，請直接使用上面的方式下載安裝，可以不用往下看。

需要 Python 3.12 至 3.14。

Windows 下如果透過終端啟動，建議使用系統管理員模式開啟 PowerShell、Windows Terminal 或 CMD；Windows 11 24H2 及以上也可以依照 [Sudo for Windows](https://learn.microsoft.com/zh-cn/windows/advanced-settings/sudo/) 的方式執行。

```cmd
# 安裝（建議使用虛擬環境）
git clone --recurse-submodules https://github.com/moesnow/March7thAssistant
cd March7thAssistant
pip install -r requirements.txt
python -m tools.i18n compile

# 啟動圖形介面
python app.py

# 執行完整運行（查看全部子命令：python main.py -h）
python main.py

# 更新
git pull
git submodule update --init --recursive
pip install -r requirements.txt
python -m tools.i18n compile
```

如果使用 `uv`，建議直接使用專案內建的 `pyproject.toml` 工作流：

```cmd
# 安裝（使用 uv）
git clone --recurse-submodules https://github.com/moesnow/March7thAssistant
cd March7thAssistant
uv sync
uv run python -m tools.i18n compile

# 啟動圖形介面
uv run python app.py

# 查看命令列說明
uv run python main.py -h

# 執行完整運行
uv run python main.py

# 執行每日實訓
uv run python main.py daily
```

<details>
<summary>開發相關</summary>

如需取得 crop 參數表示的裁切座標，可以使用小助手工具箱內「遊戲截圖」卡片的「捕捉」功能。

</details>

---

如果喜歡本專案，可以微信贊助請作者喝一杯咖啡 ☕

你的支持就是作者開發與維護專案的動力。

![sponsor](assets/app/images/sponsor.jpg)

---

## 相關專案

March7thAssistant 離不開以下開源專案與執行期依賴的幫助，感謝所有維護者與貢獻者：

- 模擬宇宙自動化 [https://github.com/CHNZYX/Auto_Simulated_Universe](https://github.com/CHNZYX/Auto_Simulated_Universe)：提供模擬宇宙相關能力
- 鋤大地自動化 [https://github.com/linruowuyin/Fhoe-Rail](https://github.com/linruowuyin/Fhoe-Rail)：提供鋤大地相關能力
- OCR 文字識別 [https://github.com/RapidAI/RapidOCR](https://github.com/RapidAI/RapidOCR)：提供遊戲內文字識別能力
- 圖形介面元件庫 [https://github.com/zhiyiYo/PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)：提供主要介面元件與互動體驗
- Mirror醬 [https://github.com/MirrorChyan/docs](https://github.com/MirrorChyan/docs)：提供更新檢查、下載分發與 CDN 加速相關能力
- 圖像處理與自動化相關依賴 `OpenCV`、`PyAutoGUI` 等：提供截圖採集、圖像處理與基礎自動化能力
- 推理加速相關依賴 `ONNX Runtime`、`OpenVINO`：為 OCR 和模型推理提供 CPU / GPU 加速支援

此外，`requirements.txt` 中還包含大量底層依賴，這裡不一一列出；同樣感謝這些專案對本專案的支援。

## Contributors
<a href="https://github.com/moesnow/March7thAssistant/graphs/contributors">

  <img src="https://contrib.rocks/image?repo=moesnow/March7thAssistant" />

</a>

## Stargazers over time

<a href="https://star-history.dera.page/#moesnow/March7thAssistant">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://star-history.dera.page/svg?repos=moesnow/March7thAssistant&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://star-history.dera.page/svg?repos=moesnow/March7thAssistant" />
   <img alt="Star History Chart" src="https://star-history.dera.page/svg?repos=moesnow/March7thAssistant" />
 </picture>
</a>
