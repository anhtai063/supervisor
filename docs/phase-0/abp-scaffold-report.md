# Scaffold thử ABP v10 · D8

**Dừng tại (b).** Studio CLI tạo solution 14 project và restore thành công qua NuGet.org trong profile tạm, không thực hiện đăng nhập ABP. Build trả mã 1. Chưa có căn cứ kết luận cần license.

## Môi trường và lệnh đã chạy

Windows, SDK 11.0.101, runtime Microsoft.NETCore.App và Microsoft.AspNetCore.App 10.0.16. `Get-Command abp`, metadata thư mục global tool và `abp help new` xác định **Volo.Abp.Studio.Cli 3.0.0**. Lần đầu, `dotnet tool list -g` không ghi được file sentinel của SDK. Lần chạy sandbox không tải được extension từ NuGet, báo `Unknown template name: app`; mã thoát CLI bằng 0 nhưng sinh 0 project. Lần có quyền mạng tải được StandardSolutionTemplates 3.0.0. Các lệnh sau chạy trong PowerShell, dùng thư mục mới ngoài source. Lệnh new yêu cầu 10.7.1, nhưng package Volo.Abp.Account.Application thực tế là **10.3.0**; bằng chứng dưới đây chỉ áp dụng cho solution đã sinh.

```powershell
$probe = Join-Path ([IO.Path]::GetTempPath()) ('phase0-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $probe | Out-Null
$env:USERPROFILE=$probe
$env:DOTNET_CLI_HOME=$probe
$env:APPDATA=$probe
$env:LOCALAPPDATA=$probe
$env:NUGET_PACKAGES=Join-Path $probe 'packages'
$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
Set-Location $probe
abp help new *> help.txt
abp new PhaseZero.Probe -t app -u no-ui -d ef --dbms PostgreSQL -v 10.7.1 -o scaffold *> scaffold.txt
Set-Location scaffold
dotnet restore PhaseZero.Probe.slnx --source https://api.nuget.org/v3/index.json *> ../restore.txt
dotnet build PhaseZero.Probe.slnx --no-restore *> ../build.txt
```

| Phép thử | Bằng chứng và kết luận |
|---|---|
| (a) Package | Đã liệt kê tham chiếu trực tiếp và dependency đã resolve bên dưới. CLI báo `Database provider: ef`, `UI framework: no-ui`, `Database management system: postgresql`. Host có Account.Web.OpenIddict và LeptonXLite. Chưa kiểm chứng đầy đủ license từng dependency. |
| (b) Restore/build/test | Restore = 0, có cảnh báo NU1504. Build = 1, CS2012 khi ghi PhaseZero.Probe.Domain.Shared.dll vì file đang bị khóa. Compiler nêu Microsoft Defender là một khả năng; tác nhân chưa xác minh. Lúc build, Studio CLI cũng đang chạy Initialize Solution. Test chưa kiểm chứng. |
| (c) EF Core/PostgreSQL local | Chưa kiểm chứng. CLI báo database connection test failed. Docker server 29.7.2 truy cập được. Chưa áp migration lên DB thử riêng. |
| (d) OpenIddict | Chưa kiểm chứng Authorization Code + PKCE hoặc private_key_jwt bằng token exchange. |
| (e) OwnerId | Chưa kiểm chứng default query filter hoặc cô lập đọc/sửa/xóa giữa hai tài khoản ở host. |

**Phương án trình PO.** Giữ Studio CLI và template Community. Chạy lại build tuần tự sau khi Initialize Solution hoàn tất, trong thư mục tạm mới nếu cần. Khi build thành công mới chạy test, xác nhận license và thực hiện (c–e). Không có căn cứ đổi công nghệ.

## Package của scaffold

Danh sách dưới đây lấy từ các csproj và khóa libraries của project.assets.json sau restore. Một dòng mỗi ID/phiên bản.

### Trực tiếp

~~~~text
AspNetCore.HealthChecks.UI 9.0.0
AspNetCore.HealthChecks.UI.Client 9.0.0
AspNetCore.HealthChecks.UI.InMemory.Storage 9.0.0
IdentityModel 7.0.0
KubernetesClient 18.0.5
Microsoft.AspNetCore.Mvc.Razor.RuntimeCompilation 10.0.2
Microsoft.EntityFrameworkCore.InMemory 10.0.2
Microsoft.EntityFrameworkCore.Tools 10.0.2
Microsoft.Extensions.FileProviders.Embedded 10.0.2
Microsoft.Extensions.Hosting 10.0.2
Microsoft.Extensions.Http.Polly 10.0.2
Microsoft.NET.Test.Sdk 17.14.1
NSubstitute 5.3.0
NSubstitute.Analyzers.CSharp 1.0.17
Serilog.AspNetCore 9.0.0
Serilog.Sinks.Async 2.1.0
Shouldly 4.3.0
Volo.Abp.Account.Application 10.3.0
Volo.Abp.Account.Application.Contracts 10.3.0
Volo.Abp.Account.HttpApi 10.3.0
Volo.Abp.Account.HttpApi.Client 10.3.0
Volo.Abp.Account.Web.OpenIddict 10.3.0
Volo.Abp.AspNetCore.MultiTenancy 10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Theme.LeptonXLite 5.3.0
Volo.Abp.AspNetCore.Serilog 10.3.0
Volo.Abp.AuditLogging.Domain 10.3.0
Volo.Abp.AuditLogging.Domain.Shared 10.3.0
Volo.Abp.AuditLogging.EntityFrameworkCore 10.3.0
Volo.Abp.Authorization 10.3.0
Volo.Abp.Autofac 10.3.0
Volo.Abp.BackgroundJobs.Abstractions 10.3.0
Volo.Abp.BackgroundJobs.Domain 10.3.0
Volo.Abp.BackgroundJobs.Domain.Shared 10.3.0
Volo.Abp.BackgroundJobs.EntityFrameworkCore 10.3.0
Volo.Abp.BlobStoring.Database.Domain 10.3.0
Volo.Abp.BlobStoring.Database.Domain.Shared 10.3.0
Volo.Abp.BlobStoring.Database.EntityFrameworkCore 10.3.0
Volo.Abp.Caching 10.3.0
Volo.Abp.Emailing 10.3.0
Volo.Abp.EntityFrameworkCore.PostgreSql 10.3.0
Volo.Abp.EntityFrameworkCore.Sqlite 10.3.0
Volo.Abp.FeatureManagement.Application 10.3.0
Volo.Abp.FeatureManagement.Application.Contracts 10.3.0
Volo.Abp.FeatureManagement.Domain 10.3.0
Volo.Abp.FeatureManagement.Domain.Shared 10.3.0
Volo.Abp.FeatureManagement.EntityFrameworkCore 10.3.0
Volo.Abp.FeatureManagement.HttpApi 10.3.0
Volo.Abp.FeatureManagement.HttpApi.Client 10.3.0
Volo.Abp.GlobalFeatures 10.3.0
Volo.Abp.Http.Client.IdentityModel 10.3.0
Volo.Abp.Identity.Application 10.3.0
Volo.Abp.Identity.Application.Contracts 10.3.0
Volo.Abp.Identity.Domain 10.3.0
Volo.Abp.Identity.Domain.Shared 10.3.0
Volo.Abp.Identity.EntityFrameworkCore 10.3.0
Volo.Abp.Identity.HttpApi 10.3.0
Volo.Abp.Identity.HttpApi.Client 10.3.0
Volo.Abp.OpenIddict.Domain 10.3.0
Volo.Abp.OpenIddict.Domain.Shared 10.3.0
Volo.Abp.OpenIddict.EntityFrameworkCore 10.3.0
Volo.Abp.PermissionManagement.Application 10.3.0
Volo.Abp.PermissionManagement.Application.Contracts 10.3.0
Volo.Abp.PermissionManagement.Domain.Identity 10.3.0
Volo.Abp.PermissionManagement.Domain.OpenIddict 10.3.0
Volo.Abp.PermissionManagement.Domain.Shared 10.3.0
Volo.Abp.PermissionManagement.EntityFrameworkCore 10.3.0
Volo.Abp.PermissionManagement.HttpApi 10.3.0
Volo.Abp.PermissionManagement.HttpApi.Client 10.3.0
Volo.Abp.SettingManagement.Application 10.3.0
Volo.Abp.SettingManagement.Application.Contracts 10.3.0
Volo.Abp.SettingManagement.Domain 10.3.0
Volo.Abp.SettingManagement.Domain.Shared 10.3.0
Volo.Abp.SettingManagement.EntityFrameworkCore 10.3.0
Volo.Abp.SettingManagement.HttpApi 10.3.0
Volo.Abp.SettingManagement.HttpApi.Client 10.3.0
Volo.Abp.Studio.Client.AspNetCore 3.0.0
Volo.Abp.Swashbuckle 10.3.0
Volo.Abp.TenantManagement.Application 10.3.0
Volo.Abp.TenantManagement.Application.Contracts 10.3.0
Volo.Abp.TenantManagement.Domain 10.3.0
Volo.Abp.TenantManagement.Domain.Shared 10.3.0
Volo.Abp.TenantManagement.EntityFrameworkCore 10.3.0
Volo.Abp.TenantManagement.HttpApi 10.3.0
Volo.Abp.TenantManagement.HttpApi.Client 10.3.0
Volo.Abp.TestBase 10.3.0
xunit 2.9.3
xunit.extensibility.execution 2.9.3
xunit.runner.visualstudio 3.1.4
~~~~

### Toàn bộ package đã resolve

~~~~text
Asp.Versioning.Abstractions/8.1.0
Asp.Versioning.Http/8.1.0
Asp.Versioning.Mvc.ApiExplorer/8.1.0
Asp.Versioning.Mvc/8.1.0
AspNetCore.HealthChecks.UI.Client/9.0.0
AspNetCore.HealthChecks.UI.Core/9.0.0
AspNetCore.HealthChecks.UI.Data/9.0.0
AspNetCore.HealthChecks.UI.InMemory.Storage/9.0.0
AspNetCore.HealthChecks.UI/9.0.0
Autofac.Extensions.DependencyInjection/11.0.0
Autofac.Extras.DynamicProxy/7.1.0
Autofac/9.1.0
Castle.Core.AsyncInterceptor/2.1.0
Castle.Core/5.2.1
DiffEngine/11.3.0
Duende.IdentityModel/7.1.0
EmptyFiles/4.4.0
Fractions/7.3.0
Grpc.Core.Api/2.57.0
Grpc.Net.Client/2.57.0
Grpc.Net.Common/2.57.0
Humanizer.Core/2.14.1
IdentityModel/7.0.0
JetBrains.Annotations/2025.2.2
KubernetesClient/18.0.5
MagicOnion.Abstractions/7.0.6
MagicOnion.Client/7.0.6
MagicOnion.Serialization.MessagePack/7.0.6
MagicOnion.Shared/7.0.6
MessagePack.Annotations/3.1.1
MessagePack/3.1.1
MessagePackAnalyzer/3.1.1
Microsoft.AspNetCore.Authentication.OpenIdConnect/10.0.2
Microsoft.AspNetCore.Authorization/10.0.2
Microsoft.AspNetCore.Cryptography.Internal/10.0.2
Microsoft.AspNetCore.Cryptography.KeyDerivation/10.0.2
Microsoft.AspNetCore.Metadata/10.0.2
Microsoft.AspNetCore.Mvc.Razor.Extensions/6.0.0
Microsoft.AspNetCore.Mvc.Razor.RuntimeCompilation/10.0.2
Microsoft.AspNetCore.Razor.Language/6.0.0
Microsoft.Bcl.AsyncInterfaces/10.0.4
Microsoft.Build.Framework/18.0.2
Microsoft.CodeAnalysis.Analyzers/3.11.0
Microsoft.CodeAnalysis.Common/5.0.0
Microsoft.CodeAnalysis.CSharp.Workspaces/5.0.0
Microsoft.CodeAnalysis.CSharp/5.0.0
Microsoft.CodeAnalysis.Razor/6.0.0
Microsoft.CodeAnalysis.Workspaces.Common/5.0.0
Microsoft.CodeAnalysis.Workspaces.MSBuild/5.0.0
Microsoft.CodeCoverage/17.14.1
Microsoft.Data.Sqlite.Core/10.0.2
Microsoft.EntityFrameworkCore.Abstractions/10.0.2
Microsoft.EntityFrameworkCore.Analyzers/10.0.2
Microsoft.EntityFrameworkCore.Design/10.0.2
Microsoft.EntityFrameworkCore.InMemory/10.0.2
Microsoft.EntityFrameworkCore.Relational/10.0.2
Microsoft.EntityFrameworkCore.Sqlite.Core/10.0.2
Microsoft.EntityFrameworkCore.Sqlite/10.0.2
Microsoft.EntityFrameworkCore.Tools/10.0.2
Microsoft.EntityFrameworkCore/10.0.2
Microsoft.Extensions.ApiDescription.Server/10.0.0
Microsoft.Extensions.Caching.Abstractions/10.0.2
Microsoft.Extensions.Caching.Abstractions/10.0.3
Microsoft.Extensions.Caching.Hybrid/9.9.0
Microsoft.Extensions.Caching.Memory/10.0.2
Microsoft.Extensions.Caching.Memory/10.0.3
Microsoft.Extensions.Configuration.Abstractions/10.0.2
Microsoft.Extensions.Configuration.Binder/10.0.2
Microsoft.Extensions.Configuration.CommandLine/10.0.2
Microsoft.Extensions.Configuration.EnvironmentVariables/10.0.2
Microsoft.Extensions.Configuration.FileExtensions/10.0.2
Microsoft.Extensions.Configuration.Json/10.0.2
Microsoft.Extensions.Configuration.UserSecrets/10.0.2
Microsoft.Extensions.Configuration/10.0.2
Microsoft.Extensions.DependencyInjection.Abstractions/10.0.3
Microsoft.Extensions.DependencyInjection.Abstractions/10.0.4
Microsoft.Extensions.DependencyInjection/10.0.2
Microsoft.Extensions.DependencyInjection/10.0.3
Microsoft.Extensions.DependencyModel/10.0.2
Microsoft.Extensions.Diagnostics.Abstractions/10.0.2
Microsoft.Extensions.Diagnostics/10.0.2
Microsoft.Extensions.FileProviders.Abstractions/10.0.2
Microsoft.Extensions.FileProviders.Composite/10.0.2
Microsoft.Extensions.FileProviders.Embedded/10.0.2
Microsoft.Extensions.FileProviders.Physical/10.0.2
Microsoft.Extensions.FileSystemGlobbing/10.0.2
Microsoft.Extensions.Hosting.Abstractions/10.0.2
Microsoft.Extensions.Hosting/10.0.2
Microsoft.Extensions.Http.Polly/10.0.2
Microsoft.Extensions.Http/10.0.2
Microsoft.Extensions.Identity.Core/10.0.2
Microsoft.Extensions.Localization.Abstractions/10.0.2
Microsoft.Extensions.Localization/10.0.2
Microsoft.Extensions.Logging.Abstractions/10.0.2
Microsoft.Extensions.Logging.Abstractions/10.0.3
Microsoft.Extensions.Logging.Configuration/10.0.2
Microsoft.Extensions.Logging.Console/10.0.2
Microsoft.Extensions.Logging.Debug/10.0.2
Microsoft.Extensions.Logging.EventLog/10.0.2
Microsoft.Extensions.Logging.EventSource/10.0.2
Microsoft.Extensions.Logging/10.0.2
Microsoft.Extensions.Logging/10.0.3
Microsoft.Extensions.Options.ConfigurationExtensions/10.0.2
Microsoft.Extensions.Options/10.0.2
Microsoft.Extensions.Options/10.0.3
Microsoft.Extensions.Primitives/10.0.2
Microsoft.Extensions.Primitives/10.0.3
Microsoft.IdentityModel.Abstractions/8.16.0
Microsoft.IdentityModel.JsonWebTokens/8.0.1
Microsoft.IdentityModel.JsonWebTokens/8.16.0
Microsoft.IdentityModel.Logging/8.16.0
Microsoft.IdentityModel.Protocols.OpenIdConnect/8.0.1
Microsoft.IdentityModel.Protocols/8.0.1
Microsoft.IdentityModel.Protocols/8.16.0
Microsoft.IdentityModel.Tokens/8.16.0
Microsoft.NET.StringTools/17.11.4
Microsoft.NET.Test.Sdk/17.14.1
Microsoft.OpenApi/2.3.0
Microsoft.TestPlatform.ObjectModel/17.14.1
Microsoft.TestPlatform.TestHost/17.14.1
Microsoft.VisualStudio.SolutionPersistence/1.0.52
Mono.TextTemplating/3.0.0
MyCSharp.HttpUserAgentParser/3.0.28
Newtonsoft.Json/13.0.3
Nito.AsyncEx.Context/5.1.2
Nito.AsyncEx.Tasks/5.1.2
Nito.Disposables/2.2.1
Npgsql.EntityFrameworkCore.PostgreSQL/10.0.0
Npgsql/10.0.0
NSubstitute.Analyzers.CSharp/1.0.17
NSubstitute/5.3.0
NUglify/1.21.17
OpenIddict.Abstractions/7.3.0
OpenIddict.Core/7.3.0
OpenIddict.Server.AspNetCore/7.3.0
OpenIddict.Server/7.3.0
OpenIddict.Validation.AspNetCore/7.3.0
OpenIddict.Validation.ServerIntegration/7.3.0
OpenIddict.Validation/7.3.0
Polly.Core/8.6.3
Polly.Extensions.Http/3.0.0
Polly/7.2.4
Polly/8.6.3
Riok.Mapperly/4.3.1
Scriban/7.0.0
Serilog.AspNetCore/9.0.0
Serilog.Extensions.Hosting/9.0.0
Serilog.Extensions.Logging/9.0.0
Serilog.Formatting.Compact/3.0.0
Serilog.Settings.Configuration/9.0.0
Serilog.Sinks.Async/2.1.0
Serilog.Sinks.Console/6.0.0
Serilog.Sinks.Debug/3.0.0
Serilog.Sinks.File/6.0.0
Serilog/4.2.0
Serilog/4.3.0
Shouldly/4.3.0
SQLitePCLRaw.bundle_e_sqlite3/2.1.11
SQLitePCLRaw.core/2.1.11
SQLitePCLRaw.lib.e_sqlite3/2.1.11
SQLitePCLRaw.provider.e_sqlite3/2.1.11
Swashbuckle.AspNetCore.Swagger/10.0.1
Swashbuckle.AspNetCore.SwaggerGen/10.0.1
Swashbuckle.AspNetCore.SwaggerUI/10.0.1
Swashbuckle.AspNetCore/10.0.1
System.CodeDom/10.0.2
System.Composition.AttributedModel/9.0.0
System.Composition.Convention/9.0.0
System.Composition.Hosting/9.0.0
System.Composition.Runtime/9.0.0
System.Composition.TypedParts/9.0.0
System.Composition/9.0.0
System.Diagnostics.EventLog/10.0.2
System.Diagnostics.EventLog/6.0.0
System.IdentityModel.Tokens.Jwt/8.0.1
System.Linq.Dynamic.Core/1.6.7
System.Management/10.0.2
TimeZoneConverter/7.2.0
Volo.Abp.Account.Application.Contracts/10.3.0
Volo.Abp.Account.Application/10.3.0
Volo.Abp.Account.HttpApi.Client/10.3.0
Volo.Abp.Account.HttpApi/10.3.0
Volo.Abp.Account.Web.OpenIddict/10.3.0
Volo.Abp.Account.Web/10.3.0
Volo.Abp.ApiVersioning.Abstractions/10.3.0
Volo.Abp.AspNetCore.Abstractions/10.3.0
Volo.Abp.AspNetCore.Bundling/10.3.0
Volo.Abp.AspNetCore.MultiTenancy/10.3.0
Volo.Abp.AspNetCore.Mvc.Contracts/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Bootstrap/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Bundling.Abstractions/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Bundling/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.MultiTenancy/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Packages/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Theme.LeptonXLite/5.3.0
Volo.Abp.AspNetCore.Mvc.UI.Theme.Shared/10.3.0
Volo.Abp.AspNetCore.Mvc.UI.Widgets/10.3.0
Volo.Abp.AspNetCore.Mvc.UI/10.3.0
Volo.Abp.AspNetCore.Mvc/10.3.0
Volo.Abp.AspNetCore.Serilog/10.3.0
Volo.Abp.AspNetCore/10.3.0
Volo.Abp.Auditing.Contracts/10.3.0
Volo.Abp.Auditing/10.3.0
Volo.Abp.AuditLogging.Domain.Shared/10.3.0
Volo.Abp.AuditLogging.Domain/10.3.0
Volo.Abp.AuditLogging.EntityFrameworkCore/10.3.0
Volo.Abp.Authorization.Abstractions/10.3.0
Volo.Abp.Authorization/10.3.0
Volo.Abp.Autofac/10.3.0
Volo.Abp.BackgroundJobs.Abstractions/10.3.0
Volo.Abp.BackgroundJobs.Domain.Shared/10.3.0
Volo.Abp.BackgroundJobs.Domain/10.3.0
Volo.Abp.BackgroundJobs.EntityFrameworkCore/10.3.0
Volo.Abp.BackgroundJobs/10.3.0
Volo.Abp.BackgroundWorkers/10.3.0
Volo.Abp.BlobStoring.Database.Domain.Shared/10.3.0
Volo.Abp.BlobStoring.Database.Domain/10.3.0
Volo.Abp.BlobStoring.Database.EntityFrameworkCore/10.3.0
Volo.Abp.BlobStoring/10.3.0
Volo.Abp.Caching/10.3.0
Volo.Abp.Castle.Core/10.3.0
Volo.Abp.Core/10.3.0
Volo.Abp.Data/10.3.0
Volo.Abp.Ddd.Application.Contracts/10.3.0
Volo.Abp.Ddd.Application/10.3.0
Volo.Abp.Ddd.Domain.Shared/10.3.0
Volo.Abp.Ddd.Domain/10.3.0
Volo.Abp.DistributedLocking.Abstractions/10.3.0
Volo.Abp.Emailing/10.3.0
Volo.Abp.EntityFrameworkCore.PostgreSql/10.3.0
Volo.Abp.EntityFrameworkCore.Sqlite/10.3.0
Volo.Abp.EntityFrameworkCore/10.3.0
Volo.Abp.EventBus.Abstractions/10.3.0
Volo.Abp.EventBus/10.3.0
Volo.Abp.ExceptionHandling/10.3.0
Volo.Abp.FeatureManagement.Application.Contracts/10.3.0
Volo.Abp.FeatureManagement.Application/10.3.0
Volo.Abp.FeatureManagement.Domain.Shared/10.3.0
Volo.Abp.FeatureManagement.Domain/10.3.0
Volo.Abp.FeatureManagement.EntityFrameworkCore/10.3.0
Volo.Abp.FeatureManagement.HttpApi.Client/10.3.0
Volo.Abp.FeatureManagement.HttpApi/10.3.0
Volo.Abp.Features/10.3.0
Volo.Abp.GlobalFeatures/10.3.0
Volo.Abp.Guids/10.3.0
Volo.Abp.Http.Abstractions/10.3.0
Volo.Abp.Http.Client.IdentityModel/10.3.0
Volo.Abp.Http.Client/10.3.0
Volo.Abp.Http/10.3.0
Volo.Abp.Identity.Application.Contracts/10.3.0
Volo.Abp.Identity.Application/10.3.0
Volo.Abp.Identity.AspNetCore/10.3.0
Volo.Abp.Identity.Domain.Shared/10.3.0
Volo.Abp.Identity.Domain/10.3.0
Volo.Abp.Identity.EntityFrameworkCore/10.3.0
Volo.Abp.Identity.HttpApi.Client/10.3.0
Volo.Abp.Identity.HttpApi/10.3.0
Volo.Abp.IdentityModel/10.3.0
Volo.Abp.Json.Abstractions/10.3.0
Volo.Abp.Json.SystemTextJson/10.3.0
Volo.Abp.Json/10.3.0
Volo.Abp.Localization.Abstractions/10.3.0
Volo.Abp.Localization/10.3.0
Volo.Abp.Mapperly/10.3.0
Volo.Abp.Minify/10.3.0
Volo.Abp.MultiTenancy.Abstractions/10.3.0
Volo.Abp.MultiTenancy/10.3.0
Volo.Abp.ObjectExtending/10.3.0
Volo.Abp.ObjectMapping/10.3.0
Volo.Abp.OpenIddict.AspNetCore/10.3.0
Volo.Abp.OpenIddict.Domain.Shared/10.3.0
Volo.Abp.OpenIddict.Domain/10.3.0
Volo.Abp.OpenIddict.EntityFrameworkCore/10.3.0
Volo.Abp.PermissionManagement.Application.Contracts/10.3.0
Volo.Abp.PermissionManagement.Application/10.3.0
Volo.Abp.PermissionManagement.Domain.Identity/10.3.0
Volo.Abp.PermissionManagement.Domain.OpenIddict/10.3.0
Volo.Abp.PermissionManagement.Domain.Shared/10.3.0
Volo.Abp.PermissionManagement.Domain/10.3.0
Volo.Abp.PermissionManagement.EntityFrameworkCore/10.3.0
Volo.Abp.PermissionManagement.HttpApi.Client/10.3.0
Volo.Abp.PermissionManagement.HttpApi/10.3.0
Volo.Abp.RemoteServices/10.3.0
Volo.Abp.Security/10.3.0
Volo.Abp.Serialization/10.3.0
Volo.Abp.SettingManagement.Application.Contracts/10.3.0
Volo.Abp.SettingManagement.Application/10.3.0
Volo.Abp.SettingManagement.Domain.Shared/10.3.0
Volo.Abp.SettingManagement.Domain/10.3.0
Volo.Abp.SettingManagement.EntityFrameworkCore/10.3.0
Volo.Abp.SettingManagement.HttpApi.Client/10.3.0
Volo.Abp.SettingManagement.HttpApi/10.3.0
Volo.Abp.Settings/10.3.0
Volo.Abp.Specifications/10.3.0
Volo.Abp.Studio.Client.AspNetCore/3.0.0
Volo.Abp.Studio.Client.Contracts/3.0.0
Volo.Abp.Studio.Client/3.0.0
Volo.Abp.Swashbuckle/10.3.0
Volo.Abp.TenantManagement.Application.Contracts/10.3.0
Volo.Abp.TenantManagement.Application/10.3.0
Volo.Abp.TenantManagement.Domain.Shared/10.3.0
Volo.Abp.TenantManagement.Domain/10.3.0
Volo.Abp.TenantManagement.EntityFrameworkCore/10.3.0
Volo.Abp.TenantManagement.HttpApi.Client/10.3.0
Volo.Abp.TenantManagement.HttpApi/10.3.0
Volo.Abp.TestBase/10.3.0
Volo.Abp.TextTemplating.Core/10.3.0
Volo.Abp.TextTemplating.Scriban/10.3.0
Volo.Abp.TextTemplating/10.3.0
Volo.Abp.Threading/10.3.0
Volo.Abp.Timing/10.3.0
Volo.Abp.UI.Navigation/10.3.0
Volo.Abp.UI/10.3.0
Volo.Abp.Uow/10.3.0
Volo.Abp.Users.Abstractions/10.3.0
Volo.Abp.Users.Domain.Shared/10.3.0
Volo.Abp.Users.Domain/10.3.0
Volo.Abp.Users.EntityFrameworkCore/10.3.0
Volo.Abp.Validation.Abstractions/10.3.0
Volo.Abp.Validation/10.3.0
Volo.Abp.VirtualFileSystem/10.3.0
xunit.abstractions/2.0.3
xunit.analyzers/1.18.0
xunit.assert/2.9.3
xunit.core/2.9.3
xunit.extensibility.core/2.9.3
xunit.extensibility.execution/2.9.3
xunit.runner.visualstudio/3.1.4
xunit/2.9.3
YamlDotNet/16.3.0
~~~~
