function Component() {
    var executable = systemInfo.productType === "windows"
        ? "@TargetDir@/Drawing Studio/Drawing Studio.exe"
        : "@TargetDir@/Drawing Studio.app/Contents/MacOS/Drawing Studio";
    installer.setValue("RunProgram", executable);
    installer.setValue("RunProgramDescription", "Open Drawing Studio");

    if (!installer.isUpdater() || installer.isCommandLineInstance())
        return;

    var finished = gui.pageWidgetByObjectName("FinishedPage");
    if (finished) {
        finished.entered.connect(function() {
            // The wizard's Restart button restarts the maintenance tool. Finish runs RunProgram.
            if (installer.status === QInstaller.Success)
                gui.clickButton(buttons.FinishButton);
        });
    }
}

Component.prototype.createOperations = function() {
    component.createOperations();
    if (systemInfo.productType === "windows") {
        component.addOperation("CreateShortcut",
            "@TargetDir@/Drawing Studio/Drawing Studio.exe",
            "@StartMenuDir@/Drawing Studio.lnk",
            "workingDirectory=@TargetDir@/Drawing Studio");
        component.addOperation("FakeStopProcessForUpdate", "Drawing Studio.exe");
    }
};
