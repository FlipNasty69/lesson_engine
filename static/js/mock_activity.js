(() => {
  "use strict";

  const button = document.getElementById("mock_activity_complete");
  if (!button) return;

  const status = document.getElementById("mock_activity_status");
  const page = document.body;
  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "Saving your activity…";
    try {
      const response = await fetch(page.dataset.mockActivityProgressUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lesson_table: page.dataset.mockActivityTable,
          row_id: page.dataset.mockActivityRow,
          activity_completed: true,
          score: 100,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Unable to save activity.");
      status.textContent = "Activity complete! Return to your lesson to continue.";
    } catch (error) {
      status.textContent = error.message;
      button.disabled = false;
    }
  });
})();
