using System.Runtime.InteropServices;
using System.Text.Json;

[assembly: DefaultDllImportSearchPaths(DllImportSearchPath.System32)]

namespace ProgressBar.Core;

// The only SQL contract with the installed CLI is this version-independent
// read-only view. A single SELECT gives a consistent snapshot between commits.
internal static class LocalDatabase
{
    private const int ReadOnly = 1, Row = 100, Done = 101;
    private const string Library = "winsqlite3.dll";

    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_open_v2([MarshalAs(UnmanagedType.LPUTF8Str)] string path, out nint db, int flags, nint vfs);
    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_close(nint db);
    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_prepare_v2(nint db, [MarshalAs(UnmanagedType.LPUTF8Str)] string sql,
        int length, out nint statement, nint tail);
    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_step(nint statement);
    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_finalize(nint statement);
    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern nint sqlite3_column_text(nint statement, int column);
    [DllImport(Library, CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_column_bytes(nint statement, int column);

    public static List<Reading> Read(ProgressSource source, double now, CancellationToken ct)
    {
        var result = new List<Reading>();
        nint db = 0, statement = 0;
        try
        {
            if (sqlite3_open_v2(source.Location, out db, ReadOnly, 0) != 0 ||
                sqlite3_prepare_v2(db, "SELECT task_json FROM progress_feed", -1, out statement, 0) != 0)
                throw new IOException();
            int status;
            while ((status = sqlite3_step(statement)) == Row)
            {
                ct.ThrowIfCancellationRequested();
                var ptr = sqlite3_column_text(statement, 0);
                var count = sqlite3_column_bytes(statement, 0);
                JsonFields.Check(ptr != 0 && count is > 0 and <= 512 * 1024);
                var row = new byte[count];
                Marshal.Copy(ptr, row, 0, count);
                using var doc = JsonDocument.Parse(row);
                result.Add(new Reading(doc.RootElement, source, now, 0, null));
            }
            if (status != Done) throw new IOException();
            return result;
        }
        finally
        {
            if (statement != 0) sqlite3_finalize(statement);
            if (db != 0) sqlite3_close(db);
        }
    }
}
