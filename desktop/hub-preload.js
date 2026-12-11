'use strict'
// Only the hub's view has this, and only when this laptop has the mail helper (mail.js): one call, which
// answers the Search page with this laptop's mail. The other pages' views have no preload at all, and
// another of the server's pages opened in this view gets nothing either. main.js checks who asks, too.

const { contextBridge, ipcRenderer } = require('electron')

if (process.argv.includes('--xrnhub-mail') && location.pathname.startsWith('/xrnhub/') && window === window.top) {
  contextBridge.exposeInMainWorld('xrnhubMail', {
    search: (q, limit) => ipcRenderer.invoke('xrnhub:mail', q, limit)
  })
}
