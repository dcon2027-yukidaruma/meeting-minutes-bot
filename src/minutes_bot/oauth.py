import argparse
import os
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

from .google import SCOPES


def main():
    parser = argparse.ArgumentParser(
        description="主催者GoogleアカウントのOAuth認証（手元PCで実行）"
    )
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("secrets/google-token.json"))
    parser.add_argument(
        "--drive-only", action="store_true", help="Whisper入力専用。Meet権限を要求しない"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="認証URLを表示し、ブラウザーを自動起動しない"
    )
    args = parser.parse_args()
    scopes = SCOPES[:1] if args.drive_only else SCOPES
    flow = InstalledAppFlow.from_client_secrets_file(str(args.client), scopes)
    credentials = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
        open_browser=not args.no_browser,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(credentials.to_json())
    args.output.chmod(0o600)
    print("OAuth認証を保存しました。内容をチャットやGitへ貼り付けないでください。")


if __name__ == "__main__":
    main()
