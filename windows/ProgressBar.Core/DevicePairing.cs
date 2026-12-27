using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using static ProgressBar.Core.JsonFields;

namespace ProgressBar.Core;

internal static class ServiceUrl
{
    public static Uri Base(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var address) ||
            !(address.Scheme == "https" || address.Scheme == "http" && address.IsLoopback) ||
            address.UserInfo.Length != 0 || address.Query.Length != 0 || address.Fragment.Length != 0)
            throw new InvalidOperationException("Введите HTTPS-адрес сервера");
        return new Uri(address.AbsoluteUri.TrimEnd('/') + "/");
    }

    public static HttpClient Client(HttpMessageHandler? handler) =>
        new(handler ?? new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false })
        { Timeout = TimeSpan.FromSeconds(10) };
}

public sealed record DeviceCode(string UserCode, Uri VerificationUri)
{
    internal string Secret { get; init; } = "";
    internal Uri? Issuer { get; init; }
    internal int Interval { get; init; }
    internal DateTimeOffset ExpiresAt { get; init; }
}

public sealed record DeviceToken(string Token, string DeviceId, string OwnerId)
{
    public override string ToString() => $"Device {DeviceId}";
}

public sealed class DevicePairing : IDisposable
{
    private readonly HttpClient http;
    private readonly Uri issuer;

    public DevicePairing(string serverUrl, HttpMessageHandler? handler = null)
    {
        issuer = ServiceUrl.Base(serverUrl);
        http = ServiceUrl.Client(handler);
    }

    private async Task<JsonElement?> SendAsync(string route, object request, CancellationToken ct)
    {
        try
        {
            using var message = new HttpRequestMessage(HttpMethod.Post, new Uri(issuer, route))
                { Content = JsonContent.Create(request) };
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(10));
            using var response = await http.SendAsync(message, HttpCompletionOption.ResponseHeadersRead, timeout.Token)
                .ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.Accepted) return null;
            if (!response.IsSuccessStatusCode)
                throw new InvalidOperationException("Сервер отклонил запрос. Получите новый код.");
            await response.Content.LoadIntoBufferAsync(16 * 1024).WaitAsync(timeout.Token).ConfigureAwait(false);
            using var doc = JsonDocument.Parse(await response.Content.ReadAsByteArrayAsync(timeout.Token).ConfigureAwait(false));
            return doc.RootElement.Clone();
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { throw; }
        catch (Exception ex) when (ex is HttpRequestException or JsonException or IOException or OperationCanceledException)
        {
            throw new InvalidOperationException("Не удалось получить ответ от сервера");
        }
    }

    public async Task<DeviceCode> BeginAsync(string name, CancellationToken cancellationToken = default)
    {
        var result = await SendAsync("v1/device/code", new { name, role = "reader" }, cancellationToken).ConfigureAwait(false);
        try
        {
            var data = result ?? throw new InvalidDataException();
            var uri = new Uri(data.Text("verificationUri", 2048), UriKind.Absolute);
            var code = data.Text("userCode", 64);
            var secret = data.Text("deviceCode", 1024);
            var interval = data.Field("interval").GetInt32();
            var expires = data.Field("expiresIn").GetInt32();
            Check(secret.Length > 0 && code.Length > 0 && interval is >= 1 and <= 60 && expires is > 0 and <= 3600);
            Check(uri.UserInfo.Length == 0 && uri.GetLeftPart(UriPartial.Authority) == issuer.GetLeftPart(UriPartial.Authority));
            return new DeviceCode(code, uri)
            {
                Secret = secret, Issuer = issuer, Interval = interval, ExpiresAt = DateTimeOffset.UtcNow.AddSeconds(expires)
            };
        }
        catch (Exception ex) when (ex is InvalidDataException or FormatException or InvalidOperationException)
        {
            throw new InvalidOperationException("Сервер вернул неверные данные подключения");
        }
    }

    public async Task<DeviceToken> WaitAsync(DeviceCode code, CancellationToken cancellationToken = default)
    {
        if (code.Issuer != issuer) throw new InvalidOperationException("Код выдан другим сервером");
        while (DateTimeOffset.UtcNow.AddSeconds(code.Interval) < code.ExpiresAt)
        {
            await Task.Delay(TimeSpan.FromSeconds(code.Interval), cancellationToken).ConfigureAwait(false);
            var result = await SendAsync("v1/device/token", new { deviceCode = code.Secret }, cancellationToken)
                .ConfigureAwait(false);
            if (result is not JsonElement data) continue;
            try
            {
                var token = new DeviceToken(data.Text("token", 4096), data.Text("deviceId", 128), data.Text("ownerId", 128));
                Check(token.Token != "" && token.OwnerId != "" && token.DeviceId != "");
                return token;
            }
            catch (Exception ex) when (ex is InvalidDataException or InvalidOperationException)
            {
                throw new InvalidOperationException("Сервер вернул неверные данные авторизации");
            }
        }
        throw new InvalidOperationException("Срок действия кода истёк");
    }

    /// <summary>False means the caller can still forget the local token, but should advise remote revocation.</summary>
    public async Task<bool> RevokeAsync(string token, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(token)) return false;
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Delete, new Uri(issuer, "v1/device"));
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
            using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken)
                .ConfigureAwait(false);
            return response.StatusCode is HttpStatusCode.NoContent or HttpStatusCode.Unauthorized;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested) { throw; }
        catch (Exception ex) when (ex is HttpRequestException or IOException or OperationCanceledException or FormatException)
        {
            return false;
        }
    }

    public void Dispose() => http.Dispose();
}
