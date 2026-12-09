# 上传到 GitHub

本目录已经是可以直接提交的仓库内容（源码 + 文档，**不含**本机账号、日志、构建产物）。
下面三种方式挑一种即可。

---

## 方式 A：网页拖拽（零安装，最省事）

1. 打开 <https://github.com/new>
2. `Repository name` 填 `wenjing-auto`，选 `Public`（想私有就选 `Private`），
   **不要**勾 "Add a README file"（本目录已有）
3. 创建后，在新仓库页面点 **uploading an existing file**
4. 把本目录（`wenjing-auto`）里的**全部内容**拖进去 → `Commit changes`

> 拖拽时会自动跳过 `.gitignore` 里被忽略的东西吗？**不会**——网页上传不看 `.gitignore`，
> 所以只拖这一份已经清干净的目录，别把 `app/dist`、`tmp`、`accounts.json` 拖进来。

## 方式 B：git 命令行

```bat
:: 装 git（任选）
winget install --id Git.Git -e

cd /d <本目录>
git init -b main
git add .
git commit -m "feat: 文旌课堂学习进度助手（CLI + GUI + 四种处理方式）"
git remote add origin https://github.com/<你的用户名>/wenjing-auto.git
git push -u origin main
```

## 方式 C：GitHub CLI

```bat
winget install --id GitHub.cli -e
gh auth login
cd /d <本目录>
gh repo create wenjing-auto --public --source . --push
```

---

## 提交前自查

```bat
git status --short
:: 下面这些不该出现在列表里
::   accounts.json  config.json  logs/  data/  tmp/  dist/  build/  *.spec  __pycache__/
```

再确认没有隐私串：

```bat
findstr /s /i /n /c:"<你的机构码>" /c:"user_token=think:%7B" *.*
```

（`user_token` 只应出现在说明文档与代码常量里，形如 `user_token=think:` 的**具体值**不应出现。）

## 想附带 exe？

仓库里默认不带二进制（`dist/` 30 MB+，每次改代码都变）。建议走 Release：

1. 本地跑 `app\打包.cmd` 生成 `app\dist\文旌课堂助手\`
2. 把这个文件夹压成 zip
3. 仓库页 → **Releases** → `Draft a new release` → 上传 zip

注意：别人下载到的 exe 是未签名的，Windows 会弹 SmartScreen 提示。
