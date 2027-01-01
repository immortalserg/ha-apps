/* Shared folder selection/mapping helpers. Only canonical paths are saved by the server. */
(function(root){
 'use strict';
 function prefix(base){return base.endsWith('/')||(!base.startsWith('/')&&/^[^:]+:$/.test(base))?base:base+'/'}
 function join(base,relative){return prefix(base)+relative}
 function relative(source,base){const start=prefix(base);if(source===base||!source.startsWith(start))throw Error('Выберите папки внутри одного хранилища.');const path=source.slice(start.length);if(!path||path.split('/').some(n=>!n||n==='.'||n==='..'||n.includes('\\')))throw Error('Некорректный путь папки.');return path}
 function overlaps(a,b){return a===b||a.startsWith(prefix(b))||b.startsWith(prefix(a))}
 function add(selection,path){if(selection.includes(path))return selection.slice();if(selection.length>=30)throw Error('Можно выбрать не более 30 папок.');if(selection.some(other=>overlaps(path,other)))throw Error('Нельзя одновременно выбрать папку и её подпапку.');return [...selection,path]}
 const api={prefix,join,relative,overlaps,add};
 if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.FolderPaths=api;
})(globalThis);
