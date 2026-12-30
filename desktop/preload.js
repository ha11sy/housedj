const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('housedj', {
  open: (url) => ipcRenderer.send('open', url),
  focus: () => ipcRenderer.send('focus'),
  server: (url) => ipcRenderer.invoke('server', url),
});
