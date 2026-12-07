function Component() {}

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
