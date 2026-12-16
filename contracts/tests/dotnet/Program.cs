using System.Text.Json.Nodes;
using Json.Schema;

var root = AppContext.BaseDirectory;
var examples = Directory.GetFiles(Path.Combine(root, "fixtures"), "*.json");
if (examples.Length == 0) throw new InvalidOperationException("Missing contract fixtures");
var options = new EvaluationOptions { RequireFormatValidation = true };
foreach (var example in examples)
{
    var name = Path.GetFileName(example);
    var schemaPath = Path.Combine(root, "v1", name.Split('.')[0] + ".schema.json");
    var schema = JsonSchema.FromText(File.ReadAllText(schemaPath));
    var actual = schema.Evaluate(JsonNode.Parse(File.ReadAllText(example)), options).IsValid;
    if (actual == name.Contains(".invalid.", StringComparison.Ordinal))
        throw new InvalidOperationException($"Unexpected validation result for {name}");
}
Console.WriteLine($"{examples.Length} contract examples passed.");
