using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace ProgressBar.Core;

internal static class JsonFields
{
    public static void Check(bool valid)
    {
        if (!valid) throw new InvalidDataException("Неверные данные прогресса");
    }

    public static JsonElement Field(this JsonElement json, string key) =>
        json.ValueKind == JsonValueKind.Object && json.TryGetProperty(key, out var item) ? item : default;

    public static string Text(this JsonElement json, string key, int limit, string fallback = "")
    {
        var item = json.Field(key);
        if (item.ValueKind == JsonValueKind.Undefined) return fallback;
        var value = item.GetString()?.Trim() ?? "";
        Check(value.Length > 0 && value.EnumerateRunes().Count() <= limit);
        return value;
    }

    public static double AsNumber(this JsonElement item)
    {
        var value = item.GetDouble();
        Check(Math.Abs(value) <= 1e15);
        return value;
    }

    public static double? Number(this JsonElement json, string key, bool signed = false)
    {
        var item = json.Field(key);
        if (item.ValueKind == JsonValueKind.Undefined) return null;
        var n = item.AsNumber();
        Check(signed || n >= 0);
        return n;
    }

    public static double[] History(this JsonElement json, int limit)
    {
        var values = json.Field("history");
        if (values.ValueKind == JsonValueKind.Undefined) return [];
        Check(values.GetArrayLength() <= limit);
        return values.EnumerateArray().Select(i => i.AsNumber()).ToArray();
    }
}

/// <summary>Normalize the same independent headline, chart and fraction as the gallery.</summary>
internal static class Presentation
{
    private sealed record Metric(string Number, string Caption, string Reading, double[] History);

    private static string Number(double? value, int? precision = null) =>
        value?.ToString(precision.HasValue ? "N" + precision : "#,0.######", CultureInfo.InvariantCulture) ?? "—";

    private static string Join(params string?[] words) => string.Join(" ", words.Where(w => !string.IsNullOrEmpty(w)));

    private static Metric ParseMetric(string key, JsonElement item, string preset)
    {
        var legacy = key == "value";
        var history = item.History(legacy ? 256 : 90);
        var sample = item.ValueKind == JsonValueKind.Number ? item.AsNumber() : item.Number("value", true);
        JsonFields.Check(item.ValueKind is JsonValueKind.Number or JsonValueKind.Object);
        if (!legacy && item.ValueKind == JsonValueKind.Object)
            foreach (var prop in item.EnumerateObject())
                JsonFields.Check(prop.Name is "value" or "history" or "unit" or "label" or "precision");
        if (sample.HasValue && (history.Length == 0 || history[^1] != sample)) history = [.. history, sample.Value];
        if (preset == "speed") JsonFields.Check(history.All(n => n >= 0));
        var precision = legacy ? null : item.Number("precision");
        JsonFields.Check(!precision.HasValue || (precision <= 6 && precision == Math.Truncate(precision.Value)));
        var label = item.Text("label", 40);
        var compact = label == "" && preset == "speed";
        if (label == "") label = preset switch { "speed" => "Speed", "loss" => "Loss", _ => legacy ? "Value" : key };
        var unit = item.Text(legacy ? "metricUnit" : "unit", 24, preset == "speed" ? "MB/s" : "");
        var number = Number(history.Length > 0 ? history[^1] : null, (int?)precision);
        return new Metric(number, Join(label, unit), Join(compact ? "" : label, number, unit), history);
    }

    public static Card Resolve(Card card, JsonElement task)
    {
        var steps = task.Field("steps");
        string[] names = [];
        if (steps.ValueKind != JsonValueKind.Undefined)
        {
            JsonFields.Check(steps.GetArrayLength() <= 32);
            names = steps.EnumerateArray().Select(s => s.GetString()?.Trim() ?? "").ToArray();
            JsonFields.Check(names.All(s => s.Length > 0 && s.EnumerateRunes().Count() <= 60));
        }
        var step = task.Number("step");
        JsonFields.Check(!step.HasValue || step >= 1 && step <= names.Length && step == Math.Truncate(step.Value));
        var position = names.Length == 0 ? 0 : card.Status == "complete" ? names.Length : (int)(step ?? 1);
        var stage = position == 0 ? "" : names[position - 1];
        var ordinal = $"Этап {position} из {names.Length}";
        var current = task.Number("current");
        var total = task.Number("total");
        var unit = task.Text("unit", 24);
        var note = task.Text("note", 200);
        var amount = current == null ? "" : Join(Number(current), total == null ? "" : "/ " + Number(total), unit);
        var percent = card.Fraction is not double part ? "" :
            part == 1 ? "100%" : $"{Math.Min(99, (int)(100 * part + 1e-6))}%";
        var view = task.Field("view");
        if (view.ValueKind != JsonValueKind.Undefined)
            foreach (var property in view.EnumerateObject())
                JsonFields.Check(property.Name is "icon" or "accent" or "time" or "main" or "visual" or "secondary" or "context");
        var mode = task.Text("preset", 12);
        var explicitPreset = mode is not ("" or "auto");
        JsonFields.Check(mode == "" || task.Field("display").ValueKind == JsonValueKind.Undefined);
        if (mode == "") mode = task.Text("display", 12, "auto");
        var legacy = task.Number("value", true) != null || task.History(256).Length != 0;
        if (mode == "auto")
        {
            if (legacy)
                mode = task.Text("label", 40).Equals("loss", StringComparison.OrdinalIgnoreCase) ? "loss" :
                    Regex.IsMatch(task.Text("metricUnit", 24), @"/(s|sec|min|h)$", RegexOptions.IgnoreCase) ? "speed" : "metric";
            else mode = names.Length > 0 ? "steps" : current != null && total == null ? "count" : "progress";
        }
        var (icon, accent) = mode switch
        {
            "progress" => ("build", "blue"),
            "count" when current != null => ("index", "gray"),
            "steps" when position > 0 => ("agent", "mint"),
            "metric" => ("active", "orange"),
            "speed" => ("download", "blue"),
            "loss" => ("train", "violet"),
            _ => throw new InvalidDataException()
        };
        icon = view.Text("icon", 16, icon);
        accent = view.Text("accent", 16, accent);
        JsonFields.Check(icon is "download" or "train" or "build" or "agent" or "index" or
            "active" or "unit" or "camera" or "clock" or "list" or "check");
        JsonFields.Check(accent is "blue" or "mint" or "gray" or "orange" or "violet");

        var values = new Dictionary<string, string>
        {
            ["title"] = card.Title, ["note"] = note, ["unit"] = unit, ["value"] = "—",
            ["percent"] = percent == "" ? "—" : percent[..^1], ["current"] = Number(current), ["total"] = Number(total),
            ["stage"] = stage == "" ? "—" : stage, ["step"] = position == 0 ? "—" : position.ToString(),
            ["steps"] = names.Length.ToString()
        };
        var raw = task.Field("metrics");
        var items = new Dictionary<string, JsonElement>();
        if (raw.ValueKind != JsonValueKind.Undefined)
        {
            foreach (var property in raw.EnumerateObject())
            {
                var name = property.Name;
                JsonFields.Check(Regex.IsMatch(name, @"\A[A-Za-z][A-Za-z0-9_-]{0,39}\z") &&
                    !values.ContainsKey(name) && name is not ("none" or "auto" or "constructor" or "prototype"));
                items.Add(name, property.Value);
            }
        }
        if (legacy) items.Add("value", task);
        var first = items.Keys.FirstOrDefault();
        string? series = null;
        if (mode is "speed" or "loss" or "metric")
        {
            var preferred = mode == "metric" ? first : mode;
            series = explicitPreset && preferred != null && items.ContainsKey(preferred) ? preferred : "value";
            JsonFields.Check(items.ContainsKey(series));
        }
        var metrics = items.ToDictionary(i => i.Key, i => ParseMetric(i.Key, i.Value, i.Key == series ? mode : ""));
        foreach (var (key, metric) in metrics) values[key] = metric.Number;

        var defaults = explicitPreset || (view.ValueKind == JsonValueKind.Undefined && raw.ValueKind == JsonValueKind.Undefined);
        var staged = defaults && mode == "steps";
        var main = view.Text("main", 40);
        var visual = view.Text("visual", 40);
        JsonFields.Check(main is "" or "auto" or "percent" or "current" or "stage" || metrics.ContainsKey(main));
        JsonFields.Check(visual is "" or "auto" or "none" or "steps" || metrics.ContainsKey(visual));
        if (main == "" && defaults)
            main = mode == "count" ? "current" : percent != "" ? "percent" :
                staged ? "step" : series ?? "$status";
        if (main is "" or "auto")
            main = percent != "" ? "percent" : first ?? (current != null ? "current" : stage != "" ? "stage" : "$status");
        if (visual == "" && defaults) visual = series ?? (staged ? "steps" : "none");
        if (visual is "" or "auto") visual = first ?? (position > 0 ? "steps" : "none");
        var primary = main switch
        {
            "percent" => percent == "" ? "—" : percent,
            "step" => ordinal,
            "$status" => card.State,
            _ => values[main]
        };
        var caption = main == "current" ? unit : metrics.GetValueOrDefault(main)?.Caption ?? "";
        var other = explicitPreset && series != null && series != main ? series :
            visual != main && metrics.ContainsKey(visual) ? visual : metrics.Keys.FirstOrDefault(k => k != main);
        var secondary = other == null ? "" : metrics[other].Reading;
        var context = main != "current" && amount.Length > 0 ? amount : main != "stage" && stage.Length > 0 ? stage : note;
        if (staged)
        {
            secondary = main == "stage" ? "" : stage;
            context = main != "step" ? ordinal : note != "" ? note : amount;
        }
        else if (explicitPreset && series == null && !metrics.ContainsKey(visual)) secondary = "";

        string Format(string key, string fallback)
        {
            var template = view.Text(key, 160);
            if (template == "") return fallback;
            const string pattern = @"\{([^{}]*)\}";
            JsonFields.Check(Regex.Replace(template, pattern, "").IndexOfAny(['{','}']) < 0);
            return Regex.Replace(template, pattern, m =>
                values.TryGetValue(m.Groups[1].Value, out var text) ? text : throw new InvalidDataException());
        }
        context = Format("context", context);
        secondary = Format("secondary", secondary);
        return card with
        {
            Icon = icon, Accent = accent, Primary = primary, Percent = percent, Caption = caption, Secondary = secondary,
            Context = context, Note = note == context || note == secondary ? "" : note, Steps = names,
            Step = position, ShowSteps = visual == "steps" && position > 0, Visual = visual,
            Metrics = metrics.Values.Select(m => m.Reading).ToArray(),
            Series = metrics.GetValueOrDefault(visual)?.History ?? []
        };
    }
}
