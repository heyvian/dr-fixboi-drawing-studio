# Drawing Studio Live Link for Rhino 8

Build the prototype with the .NET 8 SDK. It targets Rhino 8's .NET Core runtime and uses the RhinoCommon 8.21 SDK.

```sh
dotnet build rhino-live/DrawingStudioRhinoLive.csproj -c Release
```

1. In Rhino 8.21 or newer, run **PlugInManager** and install `DrawingStudioRhinoLive.rhp` from `rhino-live/bin/Release/net7.0/`. On Windows, choose the .NET Core runtime if Rhino is configured to run .NET Framework.
2. Run **DrawingStudioLiveLink** in the Rhino document you want to share. Choose a new `.3dm` filename in a local folder. Rhino prints the path and writes an initial snapshot.
3. In Drawing Studio, choose **File → Link Rhino file…** and select that snapshot. If you already have a Rhino drawing project open, use **Update model** to load the snapshot as its revision. Turn on **Update linked Rhino model automatically** in the **File** menu.
4. Edit the model in Rhino. The plugin publishes completed object, block, layer, and material edits after a short pause. Use **DrawingStudioStopLiveLink** to stop publishing. Drawing Studio can still open the last snapshot.

The plugin writes a separate snapshot and keeps the original document's file path and modified state. Snapshots are full model copies, and publishing slows down on large files accordingly. Rhino's stored render meshes carry over. For surfaces that arrive as edges only, generate render meshes in Rhino. The plugin has been compiled against RhinoCommon. It still needs an in-Rhino verification run on Windows and macOS.
