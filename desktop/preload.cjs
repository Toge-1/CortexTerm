const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('cortex', {
  call: (method, params = {}) => ipcRenderer.invoke('desktop:rpc', method, params),
  native: (action, value) => ipcRenderer.invoke('desktop:native', action, value),
  subscribe: callback => {
    const listener = (_event, message) => callback(message);
    ipcRenderer.on('desktop:event', listener);
    return () => ipcRenderer.removeListener('desktop:event', listener);
  },
});
