# Google Meet連携の調査と採用方針

確認日：2026-10-23。主催者は個人のGoogle One／Google AI契約。

## 何を再利用できるか

Meet全文文字起こしを利用できる主催者なら、その結果をAPIで取得し、Whisperを省略できる。日本語対応。APIでは発言者の参加者リソース・時刻・本文を取得できる。

公式の全文文字起こし対応一覧は Business Standard/Plus、Enterprise Starter/Standard/Plus、Teaching and Learning Upgrade、Education Plus、Workspace Individual。個人Google One／Google AI契約だけで使えるとは扱わない。画面のリアルタイム字幕、Geminiの「自動メモ生成」、全文文字起こしは別の機能。

参照：[Google Meetで文字起こしを使用する](https://support.google.com/meet/answer/12849897?hl=ja)

## 個人契約での実装

1. Meetに完成した全文文字起こしが存在すれば使用する。
2. なければMeet録画のMP4を取得し、自宅Whisperで処理する。
3. 録画も使えない／APIで取得できない場合はPC・スマホの録音をDriveへ保存し、sourceコマンドで会議に結び付ける。

録画の利用可否は契約と主催者設定で別途確認する。5TBの容量だけから録画・文字起こしの利用権を判定しない。録画が利用可能でも、会議中に実際に開始されていなければ後から復元できない。

本番の主催者アカウントと認可済み4スコープで、動作確認用のMeetスペース作成には成功した。一方、そのスペースの自動文字起こし・自動録画設定は両方ともAPIが拒否した。実際の会議には参加していない。初期の運用では `audio` を標準にし、録音をDriveへ保存して `/minutes source` で指定する。手動録画ボタンの契約上の利用可否は、このAPI結果だけでは断定しない。

## 自動開始と自動取得

Meet REST APIのSpaceConfig.artifactConfigで自動文字起こし・自動録画を個別設定できる。設定には主催者権限と `meetings.space.settings` スコープが必要。Botからは独立したPATCHで設定し、片方の権限不足で他方まで設定できなくなることを避ける。設定成功でも主催者／共同主催者が参加するまでは開始しない。

参照：[会議スペースの設定](https://developers.google.com/workspace/meet/api/guides/meeting-spaces-configuration)

Meet APIのconferenceRecordsから終了済み会議、transcripts／entriesから発言、recordingsからDriveファイルIDを取得する。録画と文字起こしは独立した成果物。文字起こしだけ有効でも録音が保存されるわけではない。

発言APIは会議終了から30日で削除されるため、完成を定期取得してDriveへ保存する。Driveに作られた文書とAPIの発言は、文書の人による編集等で一致しない場合がある。本実装は取得したAPI発言を原文として固定する。

参照：[成果物を取得する](https://developers.google.com/workspace/meet/api/guides/artifacts)、[発言一覧API](https://developers.google.com/workspace/meet/api/reference/rest/v2/conferenceRecords.transcripts.entries/list)

## 対面会議

会議室の1台のPCから参加した場合は、そのマイクが拾った全員の発言が同じ参加者名になり得る。Meetの参加者ラベルだけで個人名を保証しない。担当者や期限が発言から明示的に確認できないときは「未確認」にする。

ブラウザー字幕のDOMスクレイピングや非公開APIで全文を抜き取る方法は採用しない。認証・画面変更に弱く、録音忘れや全文欠落の対策として不安定なため。
