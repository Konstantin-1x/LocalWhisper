# Code signing policy

LocalWhisper is maintained by [Konstantin-1x](https://github.com/Konstantin-1x), who commits code, reviews contributions and approves releases and signing requests. External contributions require review. Signing accounts and repository access must use multi-factor authentication.

**Status** — LocalWhisper through v0.9.0-rc.9 is unsigned. We are seeking approval from SignPath Foundation. The following attribution applies only to future releases explicitly identified as signed under that program.

> Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org/).

Only the project's own LocalWhisper.exe and LocalWhisper-Online-Setup-x64.exe are candidates for signing. Third-party DLLs, optional NVIDIA downloads and model weights are outside this request. See the [privacy policy](PRIVACY.md) and [third-party notices](../packaging/THIRD_PARTY.md).

## Проверка загрузки

Скачивайте программу со [страницы релизов](https://github.com/Konstantin-1x/LocalWhisper/releases). Для rc.9 сравните результат команды PowerShell с записью в SHA256SUMS.txt того же выпуска.

```powershell
Get-FileHash .\LocalWhisper-Online-Setup-x64.exe -Algorithm SHA256
```

Начиная со следующей сборки по тегу, GitHub Actions создаёт подтверждения происхождения для установщика, двух ZIP-архивов, SHA256SUMS.txt и build-info.json. В GitHub CLI укажите точный тег скачанного релиза.

```powershell
$tag = Read-Host 'Тег релиза с префиксом v'
gh attestation verify .\LocalWhisper-Online-Setup-x64.exe --repo Konstantin-1x/LocalWhisper --source-ref "refs/tags/$tag" --signer-workflow Konstantin-1x/LocalWhisper/.github/workflows/windows.yml
```

Подтверждение связывает содержимое файла с репозиторием и процессом сборки. Windows отдельно проверяет Authenticode в свойствах файла на вкладке «Цифровые подписи». При несовпадении хеша или ошибке проверки заявленной подписи не запускайте файл.
