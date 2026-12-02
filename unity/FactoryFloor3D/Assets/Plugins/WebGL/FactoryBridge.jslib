mergeInto(LibraryManager.library, {
  FactoryBridge_Report: function (ptr) {
    var s = UTF8ToString(ptr);
    if (typeof window.factory3dReport === 'function') window.factory3dReport(s);
  }
});
