using System.Diagnostics;
using System.Runtime.InteropServices;
using Rhino;
using Rhino.Commands;
using Rhino.DocObjects;
using Rhino.DocObjects.Tables;
using Rhino.FileIO;
using Rhino.PlugIns;
using Rhino.UI;

namespace DrawingStudioRhinoLive;

[Guid("ed57228f-888d-4a51-a4e6-f76648db4fa0")]
public sealed class LiveLinkPlugin : PlugIn
{
    private static readonly TimeSpan EditDelay = TimeSpan.FromMilliseconds(650);
    private static readonly TimeSpan MinimumPublishInterval = TimeSpan.FromSeconds(2);
    private LiveDocument? _link;
    internal static LiveLinkPlugin Instance { get; private set; } = null!;

    public LiveLinkPlugin() => Instance = this;

    internal Result Start(RhinoDoc document, string destination)
    {
        var next = new LiveDocument(document.RuntimeSerialNumber, destination);
        try
        {
            Publish(document, next, replace: false);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            RhinoApp.WriteLine("Drawing Studio live link could not start: {0}", error.Message);
            return Result.Failure;
        }

        Stop();
        _link = next;
        RhinoDoc.AddRhinoObject += OnObjectChanged;
        RhinoDoc.DeleteRhinoObject += OnObjectChanged;
        RhinoDoc.UndeleteRhinoObject += OnObjectChanged;
        RhinoDoc.ModifyObjectAttributes += OnAttributesChanged;
        RhinoDoc.LayerTableEvent += OnLayerChanged;
        RhinoDoc.MaterialTableEvent += OnMaterialChanged;
        RhinoDoc.InstanceDefinitionTableEvent += OnBlockChanged;
        RhinoDoc.CloseDocument += OnDocumentClosed;
        RhinoApp.Idle += OnIdle;
        RhinoApp.Closing += OnClosing;
        RhinoApp.WriteLine("Drawing Studio live snapshot: {0}", destination);
        RhinoApp.WriteLine("Link this file in Drawing Studio and enable automatic updates.");
        return Result.Success;
    }

    internal bool Stop()
    {
        if (_link is null)
            return false;
        RhinoDoc.AddRhinoObject -= OnObjectChanged;
        RhinoDoc.DeleteRhinoObject -= OnObjectChanged;
        RhinoDoc.UndeleteRhinoObject -= OnObjectChanged;
        RhinoDoc.ModifyObjectAttributes -= OnAttributesChanged;
        RhinoDoc.LayerTableEvent -= OnLayerChanged;
        RhinoDoc.MaterialTableEvent -= OnMaterialChanged;
        RhinoDoc.InstanceDefinitionTableEvent -= OnBlockChanged;
        RhinoDoc.CloseDocument -= OnDocumentClosed;
        RhinoApp.Idle -= OnIdle;
        RhinoApp.Closing -= OnClosing;
        _link = null;
        return true;
    }

    private void Changed(RhinoDoc? document)
    {
        if (_link is { } link && document?.RuntimeSerialNumber == link.Serial)
            link.LastEdit = Stopwatch.GetTimestamp();
    }

    private void OnObjectChanged(object? sender, RhinoObjectEventArgs args) =>
        Changed(args.TheObject?.Document ?? sender as RhinoDoc);
    private void OnAttributesChanged(object? sender, RhinoModifyObjectAttributesEventArgs args) => Changed(args.Document);
    private void OnLayerChanged(object? sender, LayerTableEventArgs args) => Changed(args.Document);
    private void OnMaterialChanged(object? sender, MaterialTableEventArgs args) => Changed(args.Document);
    private void OnBlockChanged(object? sender, InstanceDefinitionTableEventArgs args) => Changed(args.Document);
    private void OnClosing(object? sender, EventArgs args) => Stop();
    private void OnDocumentClosed(object? sender, DocumentEventArgs args)
    {
        if (args.DocumentSerialNumber == _link?.Serial)
            Stop();
    }

    private void OnIdle(object? sender, EventArgs args)
    {
        if (_link is not { LastEdit: { } edit } link || RhinoApp.InCommand > 0 ||
            Stopwatch.GetElapsedTime(edit) < EditDelay || Stopwatch.GetElapsedTime(link.LastPublish) < MinimumPublishInterval)
            return;

        var document = RhinoDoc.FromRuntimeSerialNumber(link.Serial);
        if (document is null)
        {
            Stop();
            return;
        }
        link.LastEdit = null;
        try
        {
            Publish(document, link, replace: true);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            // A viewer or sync agent may have the snapshot open. Keep the last complete snapshot.
            link.LastEdit ??= Stopwatch.GetTimestamp();
            link.LastPublish = Stopwatch.GetTimestamp();
            if (!link.ReportedFailure)
            {
                link.ReportedFailure = true;
                RhinoApp.WriteLine("Drawing Studio live snapshot is unavailable. Will retry: {0}", error.Message);
            }
        }
    }

    private static void Publish(RhinoDoc document, LiveDocument link, bool replace)
    {
        if (!string.IsNullOrEmpty(document.Path) &&
            string.Equals(Path.GetFullPath(document.Path), link.Destination, StringComparison.OrdinalIgnoreCase))
            throw new IOException("Choose a snapshot name separate from the Rhino document.");

        var temporary = Path.Combine(Path.GetDirectoryName(link.Destination)!, $".drawing-studio-{Guid.NewGuid():N}.3dm");
        try
        {
            using var options = new FileWriteOptions
            {
                UpdateDocumentPath = false,
                IncludeRenderMeshes = true,
                IncludePreviewImage = false,
                IncludeBitmapTable = false,
                IncludeHistory = false,
                WriteUserData = false,
                SuppressDialogBoxes = true,
                SuppressAllInput = true
            };
            if (!document.Write3dmFile(temporary, options))
                throw new IOException("Rhino could not write the model snapshot.");
            File.Move(temporary, link.Destination, overwrite: replace);
            link.LastPublish = Stopwatch.GetTimestamp();
            link.ReportedFailure = false;
        }
        finally
        {
            File.Delete(temporary);
        }
    }

    private sealed class LiveDocument
    {
        internal LiveDocument(uint serial, string destination)
        {
            Serial = serial;
            Destination = destination;
        }

        internal uint Serial { get; }
        internal string Destination { get; }
        internal long? LastEdit { get; set; }
        internal long LastPublish { get; set; }
        internal bool ReportedFailure { get; set; }
    }
}

[Guid("b7c31612-e5d8-40d0-9e82-33c2d2c060b4")]
public sealed class DrawingStudioLiveLinkCommand : Command
{
    public override string EnglishName => "DrawingStudioLiveLink";

    protected override Result RunCommand(RhinoDoc doc, RunMode mode)
    {
        var dialog = new SaveFileDialog
        {
            Title = "Create a Drawing Studio live snapshot",
            FileName = "Drawing Studio Live.3dm",
            DefaultExt = "3dm",
            Filter = "Rhino model (*.3dm)|*.3dm"
        };
        if (!dialog.ShowSaveDialog())
            return Result.Cancel;
        var path = Path.GetFullPath(Path.ChangeExtension(dialog.FileName, ".3dm"));
        if (File.Exists(path))
        {
            RhinoApp.WriteLine("Choose a new .3dm filename for the Drawing Studio live snapshot.");
            return Result.Failure;
        }
        return LiveLinkPlugin.Instance.Start(doc, path);
    }
}

[Guid("7a288761-d1d1-4b14-a07b-2cd66f354cbe")]
public sealed class DrawingStudioStopLiveLinkCommand : Command
{
    public override string EnglishName => "DrawingStudioStopLiveLink";

    protected override Result RunCommand(RhinoDoc doc, RunMode mode)
    {
        if (LiveLinkPlugin.Instance.Stop())
            RhinoApp.WriteLine("Drawing Studio live link stopped. The last snapshot is still available.");
        return Result.Success;
    }
}
