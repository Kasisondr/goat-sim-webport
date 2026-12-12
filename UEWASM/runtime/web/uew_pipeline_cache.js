/* Remember startup descriptors, then compile them on the new device during the next boot. */
(() => {
  const config = Module.uewBootPipelines;
  if (!config || typeof indexedDB === "undefined") return;

  const open = new Promise((resolve, reject) => {
    const request = indexedDB.open("uewasm-boot-pipelines", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("profiles");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Pipeline cache database is blocked"));
  }).catch(() => null);

  const maxPipelines = 1500;
  const maxChars = 16 << 20;
  Module.uewCreatePipelineCache = (gpu, fingerprint) => {
    const read = async () => {
      const db = await open;
      if (!db) return null;
      return new Promise((resolve, reject) => {
        const request = db.transaction("profiles").objectStore("profiles").get(config.profile);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
    };
    const write = async (record) => {
      const db = await open;
      if (!db) return false;
      return new Promise((resolve, reject) => {
        const transaction = db.transaction("profiles", "readwrite");
        transaction.oncomplete = () => resolve(true);
        transaction.onabort = () => reject(transaction.error);
        transaction.objectStore("profiles").put(record, config.profile);
      });
    };

    const shaders = new Map(), layouts = new Map();
    const recorded = { shaders: [], layouts: [], pipelines: [] };
    const shaderIndex = new Map(), layoutIndex = new Map();
    const pending = new Map();
    let recording = true, chars = 0;

    const remember = (id, indices, source, items) => {
      if (indices.has(id)) return indices.get(id);
      const text = source.get(id);
      if (typeof text !== "string" || chars + text.length > maxChars) return -1;
      chars += text.length;
      const index = items.length;
      items.push(text);
      indices.set(id, index);
      return index;
    };

    const cache = {
      hits: 0,
      readyHits: 0,
      warmed: 0,
      learned: 0,
      shader(id, code) { if (recording) shaders.set(id, code); },
      layout(id, key) { if (recording) layouts.set(id, key); },
      pipeline(d) {
        if (!recording || recorded.pipelines.length >= maxPipelines) return;
        const layout = remember(d.layout, layoutIndex, layouts, recorded.layouts);
        const vs = remember(d.vs, shaderIndex, shaders, recorded.shaders);
        const ps = d.ps ? remember(d.ps, shaderIndex, shaders, recorded.shaders) : -1;
        if (layout < 0 || vs < 0 || (d.ps && ps < 0)) return;
        recorded.pipelines.push({ ...d, layout, vs, ps });
        cache.learned = recorded.pipelines.length;
      },
      find(d) {
        if (!pending.size) return null;
        const key = JSON.stringify(d);
        const match = pending.get(key);
        if (match) {
          pending.delete(key);
          cache.hits++;
          if (match.result) cache.readyHits++;
        }
        return match;
      },
      save() {
        recording = false;
        shaders.clear();
        layouts.clear();
        shaderIndex.clear();
        layoutIndex.clear();
        pending.clear();
        if (!recorded.pipelines.length) return Promise.resolve(false);
        const record = { build: config.build, fingerprint, ...recorded };
        console.log(`[webgpu] startup pipeline cache: ${cache.readyHits} ready, ${cache.hits} reused, ${cache.warmed} compiled`);
        return write(record).then(ok => {
          if (ok) console.log(`[webgpu] saved ${record.pipelines.length} startup pipeline recipes`);
          return ok;
        }).catch(() => false);
      },
    };

    const warm = async () => {
      const plan = await read();
      if (!plan || plan.build !== config.build || plan.fingerprint !== fingerprint) return;
      const { shaders: code, layouts: groups, pipelines } = plan;
      if (!Array.isArray(code) || !Array.isArray(groups) || !Array.isArray(pipelines) || pipelines.length > maxPipelines) return;
      let next = 0;
      console.log(`[webgpu] precompiling ${pipelines.length} startup pipeline recipes`);
      const worker = async () => {
        while (recording && next < pipelines.length) {
          const recipe = pipelines[next++];
          try {
            const d = {
              ...recipe,
              layout: gpu.pipelineLayout(groups[recipe.layout]),
              vs: gpu.shaderModule(code[recipe.vs], false),
              ps: recipe.ps < 0 ? 0 : gpu.shaderModule(code[recipe.ps], false),
            };
            const key = JSON.stringify(d);
            const entry = { result: null, promise: null };
            entry.promise = gpu.device.createRenderPipelineAsync(gpu.renderDescriptor(d)).then(result => {
              cache.warmed++;
              entry.result = result;
              return result;
            }, () => null);
            pending.set(key, entry);
            if (!await entry.promise && pending.get(key) === entry) pending.delete(key);
          } catch (error) {
            // A recipe is only a hint. The live renderer can always compile its actual descriptor.
          }
        }
      };
      await Promise.all(Array.from({ length: 12 }, worker));
    };
    warm().catch(() => {});
    return cache;
  };
})();
