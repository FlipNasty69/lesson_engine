(() => {
  const body = document.body;
  const treeElement = document.getElementById("world-tree");
  const detailElement = document.getElementById("editor-details");
  const previewElement = document.getElementById("editor-preview-card");
  const headingElement = document.getElementById("editor-inspector-heading");
  const messageElement = document.getElementById("editor-message");
  const csrfToken = document.querySelector('meta[name="world-editor-csrf"]').content;
  const state = { root: null, nodes: new Map(), selectedId: null };
  const kindLabels = {
    world: "World · Mundo",
    city: "City · Ciudad",
    district: "District · Distrito",
    building: "Building · Edificio",
    department: "Department · Departamento",
    lesson: "Lesson · Lección",
  };
  const validStatuses = ["NOT POPULATED", "IN DEVELOPMENT", "READY", "LINKED TO GAME", "ACTIVE"];

  function showMessage(message, isError = false) {
    messageElement.textContent = message || "";
    messageElement.classList.toggle("is_error", isError);
  }

  async function requestJson(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.method && options.method !== "GET") {
      headers["Content-Type"] = "application/json";
      headers["X-CSRF-Token"] = csrfToken;
    }
    const response = await fetch(url, { ...options, headers });
    const data = response.headers.get("content-type")?.includes("application/json")
      ? await response.json()
      : {};
    if (!response.ok) {
      const error = new Error(data.error || `Request failed (${response.status}).`);
      Object.assign(error, data);
      throw error;
    }
    return data;
  }

  function flatten(root) {
    const output = [];
    const visit = (node, depth = 0) => {
      output.push({ node, depth });
      node.children.forEach((child) => visit(child, depth + 1));
    };
    visit(root);
    return output;
  }

  function renderTree() {
    state.nodes.clear();
    flatten(state.root).forEach(({ node }) => state.nodes.set(node.id, node));
    const openIds = new Set([state.root.id]);
    let selected = state.nodes.get(state.selectedId);
    while (selected) {
      openIds.add(selected.id);
      selected = state.nodes.get(selected.parent_id);
    }
    state.openIds = openIds;
    treeElement.replaceChildren(makeTreeItem(state.root));
    selected = state.nodes.get(state.selectedId);
    if (selected) renderDetails(selected);
  }

  function makeTreeItem(node) {
    const details = document.createElement("details");
    details.className = "editor_tree_item";
    details.open = state.openIds?.has(node.id) || node.type === "world";
    const summary = document.createElement("summary");
    summary.setAttribute("role", "treeitem");
    summary.setAttribute("aria-label", `${kindLabels[node.type]}: ${node.name}`);
    summary.setAttribute("aria-expanded", String(details.open));
    summary.dataset.nodeId = node.id;
    summary.setAttribute("aria-current", node.id === state.selectedId ? "true" : "false");
    const marker = document.createElement("span");
    marker.className = `editor_tree_marker type_${node.type}`;
    marker.textContent = node.icon || ({ world: "⌂", city: "⌂", district: "◈", building: "▥", department: "▤", lesson: "•" }[node.type]);
    marker.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.className = "editor_tree_label";
    label.textContent = node.name;
    const type = document.createElement("span");
    type.className = "editor_tree_type";
    type.textContent = node.type;
    summary.append(marker, label, type);
    details.append(summary);
    details.addEventListener("toggle", () => {
      summary.setAttribute("aria-expanded", String(details.open));
    });
    if (node.children.length) {
      const childList = document.createElement("div");
      childList.className = "editor_tree_children";
      node.children.forEach((child) => childList.append(makeTreeItem(child)));
      details.append(childList);
    }
    return details;
  }

  function makeField(labelText, name, value, options = {}) {
    const wrapper = document.createElement("label");
    wrapper.className = "editor_field";
    wrapper.append(document.createTextNode(labelText));
    let input;
    if (options.select) {
      input = document.createElement("select");
      options.select.forEach((option) => {
        const element = document.createElement("option");
        element.value = option.value;
        element.textContent = option.label;
        element.selected = option.value === value;
        input.append(element);
      });
    } else if (options.textarea) {
      input = document.createElement("textarea");
      input.rows = options.rows || 3;
      input.value = value || "";
    } else {
      input = document.createElement("input");
      input.type = options.type || "text";
      input.value = value ?? "";
      if (options.min !== undefined) input.min = String(options.min);
      if (options.max !== undefined) input.max = String(options.max);
      if (options.step !== undefined) input.step = String(options.step);
    }
    input.name = name;
    if (options.required) input.required = true;
    if (options.disabled) input.disabled = true;
    wrapper.append(input);
    return wrapper;
  }

  function parentChoices(node) {
    const candidateTypes = {
      city: ["world"],
      district: ["city"],
      building: ["city", "district"],
      department: ["building"],
      lesson: ["building", "department"],
    }[node.type] || [];
    const descendants = new Set(flatten(node).map(({ node: item }) => item.id));
    return flatten(state.root)
      .map(({ node: item }) => item)
      .filter((item) => candidateTypes.includes(item.type) && !descendants.has(item.id))
      .map((item) => ({ value: item.id, label: `${kindLabels[item.type]} — ${item.name}` }));
  }

  function createApplicationsEditor(node, container) {
    const section = document.createElement("section");
    section.className = "editor_apps";
    const title = document.createElement("h3");
    title.textContent = "Connected applications · Aplicaciones conectadas";
    section.append(title);
    node.applications.forEach((app) => {
      const form = document.createElement("form");
      form.className = "editor_existing_app_form";
      form.append(
        makeField("Application name · Nombre", "name", app.name, { required: true }),
        makeField("Type · Tipo", "application_type", app.application_type),
        makeField("Destination URL or route · URL o ruta", "destination", app.destination),
        makeField("Integration method · Método", "integration_method", app.integration_method, {
          select: [
            { value: "link", label: "Link · Enlace" },
            { value: "internal_route", label: "Internal route · Ruta interna" },
            { value: "iframe", label: "Embedded · Incrustada" },
            { value: "same_window", label: "Same window · Misma ventana" },
            { value: "new_tab", label: "New tab · Nueva pestaña" },
          ],
        }),
        makeField("Display label · Etiqueta", "display_label", app.display_label),
      );
      const activeLabel = document.createElement("label");
      activeLabel.className = "editor_checkbox";
      const activeInput = document.createElement("input");
      activeInput.type = "checkbox";
      activeInput.name = "active";
      activeInput.checked = app.active;
      activeLabel.append(activeInput, document.createTextNode("Active · Activa"));
      form.append(activeLabel);
      const actions = document.createElement("div");
      actions.className = "editor_app_actions";
      const save = document.createElement("button");
      save.type = "submit";
      save.className = "world_secondary_button";
      save.textContent = "Save application · Guardar aplicación";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "editor_text_button danger_text";
      remove.textContent = "Remove · Quitar";
      remove.addEventListener("click", async () => {
        if (!window.confirm(`Disconnect "${app.name}"?`)) return;
        try {
          await requestJson(`/api/world/applications/${encodeURIComponent(app.id)}`, {
            method: "DELETE",
            body: JSON.stringify({ confirm: true }),
          });
          await loadWorld(node.id);
          showMessage("Application disconnected. · Aplicación desconectada.");
        } catch (error) {
          showMessage(error.message, true);
        }
      });
      actions.append(save, remove);
      form.append(actions);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const payload = Object.fromEntries(new FormData(form).entries());
        payload.active = activeInput.checked;
        try {
          await requestJson(`/api/world/applications/${encodeURIComponent(app.id)}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
          });
          await loadWorld(node.id);
          showMessage("Application updated. · Aplicación actualizada.");
        } catch (error) {
          showMessage(error.message, true);
        }
      });
      section.append(form);
    });
    const form = document.createElement("form");
    form.className = "editor_app_form";
    form.append(
      makeField("Application name · Nombre", "name", "", { required: true }),
      makeField("Type · Tipo", "application_type", ""),
      makeField("Destination URL or route · URL o ruta", "destination", ""),
      makeField("Integration method · Método", "integration_method", "link", {
        select: [
          { value: "link", label: "Link · Enlace" },
          { value: "internal_route", label: "Internal route · Ruta interna" },
          { value: "iframe", label: "Embedded · Incrustada" },
          { value: "same_window", label: "Same window · Misma ventana" },
          { value: "new_tab", label: "New tab · Nueva pestaña" },
        ],
      }),
      makeField("Display label · Etiqueta", "display_label", ""),
    );
    const activeLabel = document.createElement("label");
    activeLabel.className = "editor_checkbox";
    const activeInput = document.createElement("input");
    activeInput.type = "checkbox";
    activeInput.name = "active";
    activeLabel.append(activeInput, document.createTextNode("Active · Activa"));
    form.append(activeLabel);
    const addButton = document.createElement("button");
    addButton.type = "submit";
    addButton.className = "world_secondary_button";
    addButton.textContent = "Add application · Añadir aplicación";
    form.append(addButton);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const formData = new FormData(form);
      const payload = Object.fromEntries(formData.entries());
      payload.active = activeInput.checked;
      try {
        await requestJson(`/api/world/nodes/${encodeURIComponent(node.id)}/applications`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
        await loadWorld(node.id);
        showMessage("Application connected. It is not launched from the student placeholder. · Aplicación conectada. No se abre desde el marcador del estudiante.");
      } catch (error) {
        showMessage(error.message, true);
      }
    });
    section.append(form);
    container.append(section);
  }

  function renderDetails(node) {
    state.selectedId = node.id;
    headingElement.textContent = node.name;
    detailElement.replaceChildren();
    updatePreview(node);
    if (node.type === "world") {
      const note = document.createElement("p");
      note.className = "editor_hint";
      note.textContent = "The world root is fixed. Add cities beneath it. · La raíz del mundo es fija. Añade ciudades dentro de ella.";
      detailElement.append(note, makeCreateControls(node));
      return;
    }
    const form = document.createElement("form");
    form.id = "node-editor-form";
    form.className = "editor_form";
    form.append(
      makeField("Name · Nombre", "name", node.name, { required: true }),
      makeField("Description · Descripción", "description", node.description, { textarea: true }),
      makeField("Parent location · Lugar superior", "parent_id", node.parent_id, {
        select: parentChoices(node),
      }),
      makeField("Sibling order · Orden", "order_index", node.order_index, {
        type: "number", min: 0, step: 1,
      }),
      makeField("Map horizontal position · Posición horizontal", "map_x", node.map_x, {
        type: "number", min: 0, max: 100, step: 1,
      }),
      makeField("Map vertical position · Posición vertical", "map_y", node.map_y, {
        type: "number", min: 0, max: 100, step: 1,
      }),
      makeField("Icon · Icono", "icon", node.icon),
      makeField("Visual style · Estilo", "visual_style", node.visual_style),
      makeField("Color (CSS value) · Color", "color", node.color),
    );
    if (node.type === "lesson") {
      form.append(
        makeField("Status · Estado", "status", node.status, {
          select: validStatuses.map((status) => ({
            value: status,
            label: `${status} · ${
              { "NOT POPULATED": "SIN CONTENIDO", "IN DEVELOPMENT": "EN DESARROLLO", READY: "LISTA", "LINKED TO GAME": "CONECTADA", ACTIVE: "ACTIVA" }[status]
            }`,
          })),
        }),
        makeField("Configured destination type · Tipo de destino", "destination_type", node.destination_type || "placeholder", {
          select: [
            { value: "placeholder", label: "Placeholder only · Solo marcador" },
            { value: "external", label: "External app · Aplicación externa" },
            { value: "internal", label: "Internal route · Ruta interna" },
          ],
        }),
        makeField("Destination URL or route · URL o ruta", "destination_url", node.destination_url),
      );
    }
    form.addEventListener("input", () => {
      const selectedParent = state.nodes.get(form.elements.parent_id.value);
      updatePreview({
        ...node,
        name: form.elements.name.value,
        description: form.elements.description.value,
        icon: form.elements.icon.value,
        visual_style: form.elements.visual_style.value,
        color: form.elements.color.value,
        status: form.elements.status?.value || node.status,
        parent_id: form.elements.parent_id.value,
        parent_name: selectedParent?.name || "",
      });
    });
    const save = document.createElement("button");
    save.type = "submit";
    save.className = "world_primary_button";
    save.textContent = "Save changes · Guardar";
    form.append(save);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const payload = Object.fromEntries(new FormData(form).entries());
      payload.order_index = Number(payload.order_index);
      payload.map_x = Number(payload.map_x);
      payload.map_y = Number(payload.map_y);
      try {
        await requestJson(`/api/world/nodes/${encodeURIComponent(node.id)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        await loadWorld(node.id);
        showMessage("Changes saved. · Cambios guardados.");
      } catch (error) {
        showMessage(error.message, true);
      }
    });
    detailElement.append(form);
    const actions = document.createElement("div");
    actions.className = "editor_actions";
    actions.append(makeCreateControls(node));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "editor_delete_button";
    remove.textContent = "Delete · Eliminar";
    remove.addEventListener("click", () => deleteNode(node));
    actions.append(remove);
    detailElement.append(actions);
    if (node.type === "lesson") createApplicationsEditor(node, detailElement);
  }

  function makeCreateControls(node) {
    const wrapper = document.createElement("div");
    wrapper.className = "editor_create_controls";
    const options = {
      world: ["city"],
      city: ["district", "building"],
      district: ["building"],
      building: ["department", "lesson"],
      department: ["lesson"],
      lesson: [],
    }[node.type] || [];
    if (!options.length) return wrapper;
    const select = document.createElement("select");
    select.setAttribute("aria-label", "New location type · Tipo de lugar nuevo");
    options.forEach((type) => {
      const option = document.createElement("option");
      option.value = type;
      option.textContent = `Add ${kindLabels[type]}…`;
      select.append(option);
    });
    const button = document.createElement("button");
    button.type = "button";
    button.className = "world_secondary_button";
    button.textContent = "Add · Añadir";
    button.addEventListener("click", async () => {
      const type = select.value;
      const name = window.prompt(`Name for new ${type}:`);
      if (!name?.trim()) return;
      try {
        const result = await requestJson("/api/world/nodes", {
          method: "POST",
          body: JSON.stringify({ type, parent_id: node.id, name: name.trim() }),
        });
        await loadWorld(result.id);
        showMessage("Location added. · Lugar añadido.");
      } catch (error) {
        showMessage(error.message, true);
      }
    });
    wrapper.append(select, button);
    return wrapper;
  }

  async function deleteNode(node) {
    if (!window.confirm(`Delete "${node.name}" and everything inside it? / ¿Eliminar "${node.name}" y todo lo que contiene?`)) return;
    let payload = { confirm: true };
    try {
      let result;
      try {
        result = await requestJson(`/api/world/nodes/${encodeURIComponent(node.id)}`, {
          method: "DELETE",
          body: JSON.stringify(payload),
        });
      } catch (error) {
        if (!error.message.includes("Type the location name")) throw error;
        const confirmName = window.prompt(`This location contains ${error.descendant_count || "many"} entries. Type its exact name to continue:`);
        if (confirmName !== node.name) return;
        payload = { confirm: true, confirm_name: confirmName };
        result = await requestJson(`/api/world/nodes/${encodeURIComponent(node.id)}`, {
          method: "DELETE",
          body: JSON.stringify(payload),
        });
      }
      await loadWorld(null);
      showMessage(`Deleted ${result.deleted} location(s). · Se eliminaron ${result.deleted} lugares.`);
    } catch (error) {
      showMessage(error.message, true);
    }
  }

  function updatePreview(node) {
    previewElement.replaceChildren();
    if (node.color) previewElement.style.setProperty("--world-accent", node.color);
    else previewElement.style.removeProperty("--world-accent");
    const marker = document.createElement("span");
    marker.className = "world_location_icon";
    marker.textContent = node.icon || "⌂";
    if (node.color) marker.style.setProperty("--location-color", node.color);
    marker.setAttribute("aria-hidden", "true");
    const type = document.createElement("span");
    type.className = "world_location_type";
    type.textContent = kindLabels[node.type] || node.type;
    const name = document.createElement("strong");
    name.textContent = node.name;
    const description = document.createElement("span");
    description.className = "editor_hint";
    const parent = state.nodes.get(node.parent_id);
    description.textContent = node.description || (
      node.type === "lesson" ? node.status : `${node.children.length} child location(s)`
    );
    previewElement.append(marker, type, name, description);
    if (node.type !== "world") {
      const location = document.createElement("span");
      location.className = "editor_hint";
      location.textContent = `Inside ${node.parent_name || parent?.name || "parent location"} · Map ${node.map_x ?? 50}, ${node.map_y ?? 50}`;
      previewElement.append(location);
    }
    if (node.type !== "world") {
      const link = document.createElement("a");
      link.className = "editor_preview_link";
      link.href = `${body.dataset.worldUrl.replace(/\/$/, "")}/${encodeURIComponent(node.id)}`;
      link.textContent = "Open saved location · Abrir";
      previewElement.append(link);
    }
  }

  async function loadWorld(selectId = state.selectedId) {
    const response = await requestJson(body.dataset.treeUrl);
    state.root = response.tree;
    state.selectedId = selectId && state.nodes.has(selectId) ? selectId : selectId;
    renderTree();
    if (state.selectedId && state.nodes.has(state.selectedId)) {
      const selectedButton = treeElement.querySelector(`[data-node-id="${CSS.escape(state.selectedId)}"]`);
      selectedButton?.closest("details")?.setAttribute("open", "");
      renderDetails(state.nodes.get(state.selectedId));
    } else {
      state.selectedId = null;
      headingElement.textContent = "Select a location";
      detailElement.innerHTML = "";
      const note = document.createElement("p");
      note.className = "editor_hint";
      note.textContent = "Choose an item in the hierarchy to edit, move, or preview it. · Elige un elemento de la jerarquía para editarlo, moverlo o previsualizarlo.";
      detailElement.append(note, makeCreateControls(state.root));
      updatePreview(state.root);
    }
  }

  treeElement.addEventListener("click", (event) => {
    const item = event.target.closest("summary[data-node-id]");
    if (!item) return;
    state.selectedId = item.dataset.nodeId;
    renderDetails(state.nodes.get(state.selectedId));
    treeElement.querySelectorAll("summary[data-node-id]").forEach((summary) => {
      summary.setAttribute("aria-current", summary === item ? "true" : "false");
    });
  });

  document.getElementById("collapse-all-button").addEventListener("click", () => {
    treeElement.querySelectorAll("details").forEach((details) => {
      details.open = false;
    });
  });

  document.getElementById("undo-button").addEventListener("click", async () => {
    if (!window.confirm("Restore the hierarchy before the last saved change? / ¿Restaurar la jerarquía anterior al último cambio?")) return;
    try {
      await requestJson(body.dataset.undoUrl, { method: "POST", body: "{}" });
      await loadWorld(null);
      showMessage("Last change undone. · Último cambio deshecho.");
    } catch (error) {
      showMessage(error.message, true);
    }
  });

  const importFile = document.getElementById("import-file");
  document.getElementById("import-button").addEventListener("click", () => importFile.click());
  importFile.addEventListener("change", async () => {
    const file = importFile.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      const payload = JSON.parse(text);
      if (!window.confirm("Importing replaces the current world. A recovery snapshot will be saved. Continue? / La importación sustituye el mundo actual. Se guardará una copia de recuperación. ¿Continuar?")) return;
      const result = await requestJson(body.dataset.importUrl, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await loadWorld(null);
      showMessage(`Imported ${result.node_count} locations. · Se importaron ${result.node_count} lugares.`);
    } catch (error) {
      showMessage(error.message, true);
    } finally {
      importFile.value = "";
    }
  });

  loadWorld(null).catch((error) => {
    treeElement.textContent = error.message;
    showMessage(error.message, true);
  });
})();
