(() => {
  "use strict";

  const body = document.body;
  const tableName = body.dataset.lessonTable;
  const apiUrl = body.dataset.lessonApiTemplate.replace(
    "__LESSON_TABLE__",
    encodeURIComponent(tableName)
  );
  const progressUrl = body.dataset.progressApi;
  const dashboardUrl = body.dataset.dashboardUrl;
  const progressBar = document.getElementById("lesson_player_progress");
  const stepCount = document.getElementById("lesson_player_step_count");
  const status = document.getElementById("lesson_player_status");
  const content = document.getElementById("lesson_player_content");
  const errorBox = document.getElementById("lesson_player_error");
  const actions = document.getElementById("lesson_player_actions");
  const continueButton = document.getElementById("lesson_player_continue");
  const checkpointActions = document.getElementById("lesson_player_checkpoint_actions");
  const checkpointYes = document.getElementById("lesson_player_checkpoint_yes");
  const checkpointNo = document.getElementById("lesson_player_checkpoint_no");
  const callStatusUrl = body.dataset.callStatusUrl;
  const callSlotsUrl = body.dataset.callSlotsUrl;
  const callBookUrl = body.dataset.callBookUrl;
  const callModal = document.getElementById("lesson_call_modal");
  const callStatus = document.getElementById("lesson_call_status");
  const callSlots = document.getElementById("lesson_call_slots");
  const callLaterButton = document.getElementById("lesson_call_later");
  const callPhone = document.getElementById("lesson_call_phone");
  const callBookButton = document.getElementById("lesson_call_book");

  let rows = [];
  let currentIndex = 0;
  let timers = [];
  let mediaElements = [];
  let currentTiming = {};
  let revealHandle = null;
  let recorder = null;
  let recorderStream = null;
  let recorderContext = null;
  let recorderSource = null;
  let recorderProcessor = null;
  let recordingUrls = [];
  let selectedCallSlot = null;
  const compatibleLessonAudio = new Map([
    [
      "do_you_have_a_nickname.opus",
      "/static/audio/compatible/do_you_have_a_nickname.mp3",
    ],
    [
      "they_call_me_flip_.opus",
      "/static/audio/compatible/they_call_me_flip_.mp3",
    ],
    [
      "no_just_felipe.opus",
      "/static/audio/compatible/no_just_felipe.mp3",
    ],
  ]);

  function browserCompatibleAudioSource(value) {
    const source = String(value || "");
    const filename = source.split("/").pop();
    return compatibleLessonAudio.get(filename) || source;
  }

  function encodeWav(chunks, sampleRate) {
    const frameCount = chunks.reduce((total, chunk) => total + chunk.length, 0);
    const samples = new Float32Array(frameCount);
    let offset = 0;
    chunks.forEach((chunk) => {
      samples.set(chunk, offset);
      offset += chunk.length;
    });

    const buffer = new ArrayBuffer(44 + frameCount * 2);
    const view = new DataView(buffer);
    const writeText = (position, text) => {
      for (let index = 0; index < text.length; index += 1) {
        view.setUint8(position + index, text.charCodeAt(index));
      }
    };

    writeText(0, "RIFF");
    view.setUint32(4, 36 + frameCount * 2, true);
    writeText(8, "WAVE");
    writeText(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeText(36, "data");
    view.setUint32(40, frameCount * 2, true);

    let dataOffset = 44;
    for (let index = 0; index < frameCount; index += 1) {
      const sample = Math.max(-1, Math.min(1, samples[index]));
      view.setInt16(
        dataOffset,
        sample < 0 ? sample * 0x8000 : sample * 0x7fff,
        true
      );
      dataOffset += 2;
    }

    return new Blob([buffer], { type: "audio/wav" });
  }

  function clearScheduledWork() {
    timers.forEach(window.clearTimeout);
    timers = [];
    if (revealHandle !== null) {
      window.clearTimeout(revealHandle);
      revealHandle = null;
    }
    mediaElements.forEach((media) => {
      media.onended = null;
      media.onerror = null;
      media.onplay = null;
      media.pause();
    });
    mediaElements = [];
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    }
    recorder = null;
    if (recorderProcessor) {
      recorderProcessor.onaudioprocess = null;
      recorderProcessor.disconnect();
    }
    recorderProcessor = null;
    if (recorderSource) recorderSource.disconnect();
    recorderSource = null;
    if (recorderContext && recorderContext.state !== "closed") recorderContext.close();
    recorderContext = null;
    if (recorderStream) recorderStream.getTracks().forEach((track) => track.stop());
    recorderStream = null;
    recordingUrls.forEach((url) => URL.revokeObjectURL(url));
    recordingUrls = [];
  }

  function addTimer(callback, delay) {
    if (Number.isFinite(delay) && delay > 0) {
      timers.push(window.setTimeout(callback, delay));
    } else {
      callback();
    }
  }

  function activeMarkerTopic(index) {
    let topic = "";
    const phraseSection = /^Marker\s+\d+\s*:\s*Phrase\b/i;
    for (let rowIndex = 0; rowIndex <= index; rowIndex += 1) {
      const blocks = rows[rowIndex].blocks;
      const sectionTitle = blocks.find((block) => block.column === "section_title");
      if (!phraseSection.test(sectionTitle?.value || "")) continue;
      const phrase = blocks.find((block) => block.column === "target_phrase");
      if (phrase?.value) {
        topic = phrase.value.replace(/<\/?mark>/gi, "").trim();
      }
    }
    return topic;
  }

  function segmentProgress() {
    progressBar.replaceChildren();
    rows.forEach((_, index) => {
      const segment = document.createElement("span");
      segment.className = "lesson_player_progress_segment";
      const fill = document.createElement("span");
      if (index < currentIndex) {
        fill.style.width = "100%";
      } else if (index === currentIndex) {
        fill.style.width = "100%";
      }
      segment.append(fill);
      progressBar.append(segment);
    });
    const percent = rows.length ? Math.round((currentIndex / rows.length) * 100) : 0;
    progressBar.setAttribute("aria-valuenow", String(percent));
  }

  function safeLink(value) {
    try {
      const url = new URL(value, window.location.origin);
      return url.origin === window.location.origin ? url : null;
    } catch (_error) {
      return null;
    }
  }

  function appendMarkedText(parent, value) {
    const text = String(value || "");
    const markedText = /<mark>([\s\S]*?)<\/mark>/gi;
    let lastIndex = 0;
    let match;
    while ((match = markedText.exec(text)) !== null) {
      parent.append(document.createTextNode(text.slice(lastIndex, match.index)));
      const mark = document.createElement("mark");
      mark.textContent = match[1];
      parent.append(mark);
      lastIndex = markedText.lastIndex;
    }
    parent.append(document.createTextNode(text.slice(lastIndex)));
  }

  function createTextBlock(block, className, parent) {
    const element = document.createElement("p");
    element.className = className;
    if (["target_phrase", "prompt_en"].includes(block.column)) {
      appendMarkedText(element, block.value);
    } else {
      element.textContent = block.value || "";
    }
    parent.append(element);
  }

  function createAudioPill(audioElement) {
    if (!audioElement) return null;

    const pill = document.createElement("div");
    pill.className = "lesson_player_audio_pill";
    pill.dataset.column = audioElement.dataset.column || "";

    const playButton = document.createElement("button");
    playButton.type = "button";
    playButton.className = "lesson_player_audio_play";
    playButton.setAttribute("aria-label", "Play audio");
    playButton.textContent = "▶";

    const progress = document.createElement("div");
    progress.className = "lesson_player_audio_progress";
    progress.setAttribute("aria-hidden", "true");

    const fill = document.createElement("span");
    fill.className = "lesson_player_audio_progress_fill";
    const dot = document.createElement("span");
    dot.className = "lesson_player_audio_progress_dot";
    progress.append(fill, dot);

    audioElement.controls = false;
    pill.append(playButton, progress);
    pill.append(audioElement);

    const syncPlayState = () => {
      const playing = !audioElement.paused && !audioElement.ended;
      playButton.textContent = playing ? "Ⅱ" : "▶";
      playButton.setAttribute(
        "aria-label",
        playing ? "Pause audio" : "Play audio"
      );
    };

    playButton.addEventListener("click", () => {
      if (audioElement.paused || audioElement.ended) {
        audioElement.play().catch(() => {});
      } else {
        audioElement.pause();
      }
    });
    audioElement.addEventListener("play", syncPlayState);
    audioElement.addEventListener("pause", syncPlayState);
    audioElement.addEventListener("ended", syncPlayState);
    audioElement.addEventListener("timeupdate", () => {
      const duration = Number.isFinite(audioElement.duration)
        ? audioElement.duration
        : 0;
      const percent =
        duration > 0
          ? Math.max(0, Math.min(100, (audioElement.currentTime / duration) * 100))
          : 0;
      fill.style.width = `${percent}%`;
      dot.style.left = `${percent}%`;
    });
    audioElement.addEventListener("loadedmetadata", () => {
      const duration = Number.isFinite(audioElement.duration)
        ? audioElement.duration
        : 0;
      pill.dataset.duration = duration ? `${duration.toFixed(1)}s` : "";
    });

    const syncVisibility = () => {
      pill.hidden = audioElement.hidden;
    };
    syncVisibility();
    if (typeof MutationObserver !== "undefined") {
      const observer = new MutationObserver(syncVisibility);
      observer.observe(audioElement, { attributes: true, attributeFilter: ["hidden"] });
    }

    return pill;
  }

  function appendMedia(block, stage, hasPromptAudio) {
    if (!block.value) return null;
    const source = browserCompatibleAudioSource(block.value);
    const url = safeLink(source);
    if (!url && !/^https:\/\//i.test(block.value)) return null;
    let media;
    if (block.role === "image") {
      media = document.createElement("img");
      media.alt = block.specs.alt || "Lesson illustration";
      media.src = block.value;
      media.className = "lesson_player_media";
    } else {
      media = document.createElement(block.role);
      media.src = source;
      media.className =
        block.role === "audio"
          ? "lesson_player_media_audio"
          : "lesson_player_media";
      media.controls = block.specs.media_controls !== false || block.role === "audio";
      media.preload = "metadata";
      media.dataset.column = block.column;
      if (
        block.specs.autoplay === true ||
        (block.role === "audio" && Number(currentTiming.audio_delay_ms) > 0) ||
        (hasPromptAudio &&
          ["prompt_audio", "audio_example"].includes(block.column))
      ) {
        media.dataset.autoplay = "true";
      }
      mediaElements.push(media);
    }
    stage.append(media);
    return media;
  }

  function renderRow(index) {
    clearScheduledWork();
    currentIndex = index;
    const row = rows[currentIndex];
    currentTiming = row.timing_instructions || {};
    const blocksByColumn = new Map(row.blocks.map((block) => [block.column, block]));
    const sectionTitle = blocksByColumn.get("section_title")?.value || "";
    const isMarkerSlide = /^Marker\s+\d+\s*:/i.test(sectionTitle);
    const isQuestionRecordingSlide = [4, 12, 21].includes(row.row_id);
    const isAskRecordingSlide = [7, 15, 25].includes(row.row_id);
    const isRecordingSlide =
      isQuestionRecordingSlide || isAskRecordingSlide;
    const askInstructions = {
      7: "Ahora tú pide el nombre",
      15: "Ahora tú pide el apellido",
      25: "Y ahora tú pregunta por el apodo",
    };
    const isCheckpoint = /^checkpoint$/i.test(sectionTitle.trim());
    content.replaceChildren();
    errorBox.hidden = true;
    status.hidden = true;
    content.hidden = false;
    actions.hidden = false;
    continueButton.hidden = isCheckpoint;
    continueButton.disabled = isRecordingSlide;
    checkpointActions.hidden = !isCheckpoint;
    stepCount.textContent = `Step ${currentIndex + 1} of ${rows.length}`;
    segmentProgress();

    const stage = document.createElement("div");
    stage.className = "lesson_player_media_stage";
    const bodyZone = document.createElement("div");
    bodyZone.className = "lesson_player_body";
    const mediaToAutoplay = [];
    const mediaByColumn = new Map();
    row.blocks.forEach((block) => {
      if (
        ["text_primary", "text_secondary"].includes(block.role) &&
        !String(block.value || "").trim()
      ) {
        return;
      }
      if (
        block.role !== "text_primary" &&
        (block.role === "image" || block.role === "audio" || block.role === "video")
      ) {
        const media = appendMedia(
          block,
          stage,
          Boolean(blocksByColumn.get("prompt_audio")?.value)
        );
        if (media) {
          const columnMedia = mediaByColumn.get(block.column) || [];
          columnMedia.push(media);
          mediaByColumn.set(block.column, columnMedia);
        }
        if (
          media &&
          media.dataset.autoplay === "true" &&
          !(isRecordingSlide && block.column === "test_check_audio") &&
          !(isAskRecordingSlide && block.role === "audio")
        ) {
          mediaToAutoplay.push({ column: block.column, media });
        }
      }
    });

    const promptColumns = ["prompt_en", "prompt_feliponetica", "prompt_es"];
    const sentenceColumns = [
      "target_phrase",
      "feliponetica",
      "spanish_text",
      "translation_hint",
      "transcript_hint",
      "explanation_es",
    ];
    const handledColumns = new Set([
      ...promptColumns,
      ...sentenceColumns,
      "test_check_en",
      "test_check_feliponetica",
      "section_title",
      "yes_no_buttons",
      "recoding_button",
      "callendar_route",
    ]);

    function appendTextColumn(column, card) {
      const block = blocksByColumn.get(column);
      if (!block?.value || !["text_primary", "text_secondary"].includes(block.role)) {
        return;
      }
      if (["feliponetica", "prompt_feliponetica"].includes(column)) {
        createTextBlock(block, "lesson_player_pronunciation", card);
      } else if (["spanish_text", "explanation_es", "prompt_es"].includes(column)) {
        createTextBlock(block, "lesson_player_translation lesson_player_spanish", card);
      } else {
        createTextBlock(
          block,
          column === "prompt_en" ? "lesson_player_prompt" : "lesson_player_phrase",
          card
        );
      }
    }

    function appendTextCard(className, columns, audioColumn) {
      const card = document.createElement("section");
      card.className = `lesson_player_text_card ${className}`;
      const textGroup = document.createElement("div");
      textGroup.className = "lesson_player_text_group";
      columns.forEach((column) => appendTextColumn(column, textGroup));
      if (textGroup.childElementCount) card.append(textGroup);
      const audios = audioColumn ? mediaByColumn.get(audioColumn) || [] : [];
      audios.forEach((audio) => card.append(createAudioPill(audio)));
      if (card.childElementCount) bodyZone.append(card);
    }

    appendTextCard("lesson_player_prompt_card", promptColumns, "prompt_audio");
    appendTextCard("lesson_player_sentence_card", sentenceColumns, "audio_example");

    const additionalText = row.blocks.filter(
      (block) =>
        !handledColumns.has(block.column) &&
        block.zone === "body" &&
        ["text_primary", "text_secondary"].includes(block.role) &&
        String(block.value || "").trim()
    );
    if (additionalText.length) {
      const card = document.createElement("section");
      card.className = "lesson_player_text_card";
      additionalText.forEach((block) => {
        createTextBlock(
          block,
          ["spanish_text", "explanation_es", "prompt_es"].includes(block.column)
            ? "lesson_player_translation lesson_player_spanish"
            : "lesson_player_translation",
          card
        );
      });
      bodyZone.append(card);
    }

    const recordingTextElements = isRecordingSlide
      ? Array.from(bodyZone.querySelectorAll(".lesson_player_text_card p"))
      : [];
    function setRecordingTextVisible(visible) {
      recordingTextElements.forEach((element) => {
        element.hidden = !visible;
      });
    }

    if (isRecordingSlide) {
      setRecordingTextVisible(false);
      const lessonAudios = Array.from(mediaByColumn.values()).flat();
      if (isAskRecordingSlide) {
        lessonAudios.forEach((audio) => {
          audio.hidden = true;
        });
      }
      const referenceAudios = mediaByColumn.get("test_check_audio") || [];
      referenceAudios.forEach((audio) => {
        audio.hidden = true;
      });
      const answerText = blocksByColumn.get("test_check_en");
      const answerPronunciation = blocksByColumn.get("test_check_feliponetica");
      const answerCard = document.createElement("section");
      answerCard.className = "lesson_player_text_card lesson_player_answer_card";
      if (answerText?.value) {
        createTextBlock(answerText, "lesson_player_phrase", answerCard);
      }
      if (answerPronunciation?.value) {
        createTextBlock(
          answerPronunciation,
          "lesson_player_pronunciation",
          answerCard
        );
      }
      referenceAudios.forEach((audio) => answerCard.append(createAudioPill(audio)));
      answerCard.hidden = true;
      if (answerCard.childElementCount) bodyZone.append(answerCard);

      const recorderBox = document.createElement("section");
      recorderBox.className = "lesson_player_recorder";
      const recorderLabel = document.createElement("p");
      recorderLabel.className = "lesson_player_recorder_label";
      recorderLabel.textContent =
        askInstructions[row.row_id] || "Graba tu respuesta";
      const recorderControls = document.createElement("div");
      recorderControls.className = "lesson_player_recorder_controls";
      const startRecording = document.createElement("button");
      startRecording.className = "lesson_player_record_button";
      startRecording.type = "button";
      startRecording.setAttribute("aria-label", "Graba tu respuesta");
      startRecording.title = "Graba tu respuesta";
      const microphoneIcon = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "svg"
      );
      microphoneIcon.setAttribute("viewBox", "0 0 24 24");
      microphoneIcon.setAttribute("aria-hidden", "true");
      const microphoneShape = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "path"
      );
      microphoneShape.setAttribute(
        "d",
        "M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.93V21H8v2h8v-2h-3v-3.07A7 7 0 0 0 19 11h-2Z"
      );
      microphoneIcon.append(microphoneShape);
      startRecording.append(microphoneIcon);
      const stopRecording = document.createElement("button");
      stopRecording.className = "lesson_player_stop_button";
      stopRecording.type = "button";
      stopRecording.textContent = "Detener";
      stopRecording.setAttribute("aria-label", "Detener grabación");
      stopRecording.disabled = true;
      const recordingStatus = document.createElement("p");
      recordingStatus.className = "lesson_player_recording_status";
      recordingStatus.setAttribute("role", "status");
      recorderControls.append(startRecording, stopRecording);
      recorderBox.append(recorderLabel, recorderControls, recordingStatus);
      bodyZone.append(recorderBox);

      let studentAudio = null;
      function updateRecordingGate() {
        continueButton.disabled = !studentAudio;
        recordingStatus.textContent = studentAudio
          ? "Grabación lista. Escucha ambas grabaciones para continuar."
          : isAskRecordingSlide
            ? ""
            : "Graba tu respuesta.";
      }
      updateRecordingGate();
      startRecording.addEventListener("click", async () => {
        if (window.isSecureContext === false) {
          recordingStatus.textContent =
            "Microphone recording requires HTTPS or localhost.";
          return;
        }
        if (!navigator.mediaDevices?.getUserMedia) {
          recordingStatus.textContent =
            "Audio recording is not supported in this browser.";
          return;
        }
        try {
          if (studentAudio) {
            studentAudio.remove();
            studentAudio = null;
          }
          setRecordingTextVisible(false);
          continueButton.disabled = true;
          if (isAskRecordingSlide) {
            lessonAudios.forEach((audio) => {
              audio.hidden = true;
            });
          }
          referenceAudios.forEach((audio) => {
            audio.hidden = true;
          });
          answerCard.hidden = true;
          recorderStream = await navigator.mediaDevices.getUserMedia({ audio: true });
          const AudioContextClass =
            window.AudioContext || window.webkitAudioContext;
          if (!AudioContextClass) {
            recorderStream.getTracks().forEach((track) => track.stop());
            recorderStream = null;
            throw new Error("Audio recording is not supported in this browser.");
          }
          recorderContext = new AudioContextClass();
          await recorderContext.resume();
          recorderSource = recorderContext.createMediaStreamSource(recorderStream);
          recorderProcessor = recorderContext.createScriptProcessor(4096, 1, 1);
          const pcmChunks = [];
          recorderProcessor.onaudioprocess = (event) => {
            const input = event.inputBuffer.getChannelData(0);
            pcmChunks.push(new Float32Array(input));
          };
          recorderSource.connect(recorderProcessor);
          recorderProcessor.connect(recorderContext.destination);
          recorder = {
            state: "recording",
            stop: () => {
              if (recorder.state === "inactive") return;
              recorder.state = "inactive";
              recorderProcessor.onaudioprocess = null;
              recorderProcessor.disconnect();
              recorderProcessor = null;
              recorderSource.disconnect();
              recorderSource = null;
              const wavBlob = pcmChunks.length
                ? encodeWav(pcmChunks, recorderContext.sampleRate)
                : null;
              recorderContext.close();
              recorderContext = null;
              recorderStream.getTracks().forEach((track) => track.stop());
              recorderStream = null;
              stopRecording.disabled = true;

              if (!wavBlob) {
                startRecording.disabled = false;
                recordingStatus.textContent =
                  "No se capturó audio. Inténtalo de nuevo.";
                return;
              }
              const recordingUrl = URL.createObjectURL(wavBlob);
              recordingUrls.push(recordingUrl);
              studentAudio = document.createElement("audio");
              studentAudio.controls = true;
              studentAudio.preload = "metadata";
              studentAudio.className = "lesson_player_media_audio";
              studentAudio.src = recordingUrl;
              studentAudio.load();
              recorderBox.append(createAudioPill(studentAudio));
              mediaElements.push(studentAudio);
              startRecording.disabled = false;
              if (recorderStream) {
                recorderStream.getTracks().forEach((track) => track.stop());
                recorderStream = null;
              }
              referenceAudios.forEach((audio) => {
                audio.hidden = false;
              });
              lessonAudios.forEach((audio) => {
                audio.hidden = false;
              });
              answerCard.hidden = false;
              setRecordingTextVisible(true);
              recordingStatus.textContent = "Grabación lista.";
              updateRecordingGate();
            },
          };
          startRecording.disabled = true;
          stopRecording.disabled = false;
          recordingStatus.textContent = "Grabando…";
        } catch (error) {
          startRecording.disabled = false;
          if (error.name === "NotAllowedError" || error.name === "PermissionDeniedError") {
            recordingStatus.textContent =
              "Microphone permission was not allowed.";
          } else if (error.name === "NotFoundError" || error.name === "DevicesNotFoundError") {
            recordingStatus.textContent =
              "No microphone was found.";
          } else if (error.name === "NotReadableError") {
            recordingStatus.textContent =
              "The microphone is being used by another app.";
          } else {
            recordingStatus.textContent =
              error.message || "Microphone access was not available.";
          }
          if (recorderStream) {
            recorderStream.getTracks().forEach((track) => track.stop());
            recorderStream = null;
          }
        }
      });
      stopRecording.addEventListener("click", () => {
        if (recorder && recorder.state !== "inactive") recorder.stop();
        stopRecording.disabled = true;
      });
    }

    if (stage.childElementCount) content.append(stage);
    if (bodyZone.childElementCount) content.append(bodyZone);

    if (isCheckpoint) {
      const choices = String(
        blocksByColumn.get("yes_no_buttons")?.value || ""
      );
      const target = choices.match(
        /false\s*=\s*return\s+to\s+slide\s+id\s+(\d+)/i
      );
      checkpointNo.hidden = !target;
      checkpointNo.dataset.returnRowId = target ? target[1] : "";
    }

    addTimer(() => {
      const prompt = mediaToAutoplay.find((item) => item.column === "prompt_audio");
      const sentence = mediaToAutoplay.find((item) => item.column === "audio_example");
      if (!prompt || !sentence) {
        mediaToAutoplay.forEach(({ media }) => {
          media.play().catch(() => {
            media.controls = true;
          });
        });
        return;
      }

      let sentenceScheduled = false;
      const playSentenceAfterPrompt = () => {
        if (
          sentenceScheduled ||
          !mediaElements.includes(prompt.media) ||
          !mediaElements.includes(sentence.media)
        ) {
          return;
        }
        sentenceScheduled = true;
        prompt.media.onended = null;
        prompt.media.onerror = null;
        timers.push(window.setTimeout(() => {
          sentence.media.play().catch(() => {
            sentence.media.controls = true;
          });
        }, 1000));
      };

      prompt.media.onended = playSentenceAfterPrompt;
      prompt.media.onerror = playSentenceAfterPrompt;
      prompt.media.play().catch(() => {
        prompt.media.controls = true;
        playSentenceAfterPrompt();
      });
    }, Number(currentTiming.audio_delay_ms) || 0);

    if (
      tableName !== "lesson_1" &&
      !isRecordingSlide &&
      Number(currentTiming.reveal_text_at_ms) > 0
    ) {
      bodyZone.classList.add("lesson_player_reveal_pending");
      bodyZone.hidden = true;
      revealHandle = window.setTimeout(() => {
        bodyZone.hidden = false;
        bodyZone.classList.remove("lesson_player_reveal_pending");
        revealHandle = null;
      }, Number(currentTiming.reveal_text_at_ms));
    }

    const autoAdvance = Number(currentTiming.auto_advance_ms);
    if (autoAdvance > 0) {
      addTimer(() => continueStep(), autoAdvance);
    }
  }

  async function saveProgress(rowId, completed) {
    const response = await fetch(progressUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        lesson_table: tableName,
        row_id: rowId,
        completed,
        activity_completed: false,
      }),
    });
    if (!response.ok) {
      const result = await response.json().catch(() => ({}));
      throw new Error(result.error || `Unable to save progress (${response.status})`);
    }
  }

  async function continueStep() {
    if (continueButton.disabled) return;
    clearScheduledWork();
    try {
      await saveProgress(rows[currentIndex].row_id, true);
      if (currentIndex + 1 < rows.length) {
        renderRow(currentIndex + 1);
      } else {
        showCompletion();
      }
    } catch (error) {
      showError(error.message);
    }
  }

  function showCompletion() {
    content.replaceChildren();
    const section = document.createElement("section");
    section.className = "lesson_player_completion";
    const heading = document.createElement("h1");
    heading.textContent = "Lesson complete!";
    const link = document.createElement("a");
    link.className = "lesson_player_dashboard_link";
    link.href = dashboardUrl;
    link.textContent = "Continue";
    const callActions = document.createElement("div");
    callActions.className = "lesson_player_call_actions";
    section.append(heading, link, callActions);
    content.append(section);
    actions.hidden = true;
    stepCount.textContent = "Complete";
    progressBar.querySelectorAll(".lesson_player_progress_segment span").forEach((fill) => {
      fill.style.width = "100%";
    });
    progressBar.setAttribute("aria-valuenow", "100");
    loadCallAction(callActions);
  }

  async function loadCallAction(parent) {
    try {
      const response = await fetch(callStatusUrl, { credentials: "same-origin" });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "Call status is unavailable.");
      if (result.can_book_call) {
        const button = document.createElement("button");
        button.className = "lesson_player_call_cta";
        button.type = "button";
        button.textContent = "Book your one-time 15-minute call";
        button.addEventListener("click", openCallScheduler);
        parent.append(button);
      } else if (result.has_active_call) {
        const booked = document.createElement("p");
        booked.className = "lesson_player_call_booked";
        booked.textContent =
          "Your call is booked. You can keep completing lessons; they will be added to your call.";
        parent.append(booked);
      } else if (result.booked_at) {
        const booked = document.createElement("p");
        booked.className = "lesson_player_call_booked";
        booked.textContent = "Your one-time call has already been booked.";
        parent.append(booked);
      }
    } catch (error) {
      const notice = document.createElement("p");
      notice.className = "lesson_player_call_notice";
      notice.textContent = error.message;
      parent.append(notice);
    }
  }

  function openCallScheduler() {
    callModal.hidden = false;
    callStatus.textContent = "Loading available times…";
    callPhone.focus();
    loadCallSlots(false);
  }

  async function loadCallSlots(showLaterDates) {
    selectedCallSlot = null;
    callBookButton.disabled = true;
    callSlots.replaceChildren();
    callLaterButton.hidden = true;
    callStatus.textContent = "Checking the calendar…";
    try {
      const response = await fetch(
        `${callSlotsUrl}?later=${showLaterDates ? "1" : "0"}`,
        { credentials: "same-origin" }
      );
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "Could not load appointment times.");
      if (result.extended_due_to_no_nearby_slots) {
        callStatus.textContent =
          "No open times in the next 3 days. Showing later available dates.";
      } else {
        callStatus.textContent = result.slots.length
          ? "Times shown in America/Monterrey."
          : "No available times were found in the next 14 days.";
      }
      callLaterButton.hidden =
        showLaterDates ||
        result.extended_due_to_no_nearby_slots ||
        result.slots.length === 0;
      const groups = new Map();
      result.slots.forEach((slot) => {
        if (!groups.has(slot.date)) groups.set(slot.date, []);
        groups.get(slot.date).push(slot);
      });
      groups.forEach((dateSlots, dateLabel) => {
        const day = document.createElement("section");
        day.className = "lesson_player_call_day";
        const heading = document.createElement("h3");
        heading.textContent = dateLabel;
        const options = document.createElement("div");
        options.className = "lesson_player_call_day_slots";
        dateSlots.forEach((slot) => {
          const button = document.createElement("button");
          button.className = "lesson_player_call_slot";
          button.type = "button";
          button.textContent = slot.time;
          button.addEventListener("click", () => {
            callSlots
              .querySelectorAll(".lesson_player_call_slot")
              .forEach((option) => option.classList.remove("is_selected"));
            button.classList.add("is_selected");
            selectedCallSlot = slot.start;
            callBookButton.disabled = !callPhone.value.trim();
          });
          options.append(button);
        });
        day.append(heading, options);
        callSlots.append(day);
      });
    } catch (error) {
      callStatus.textContent = error.message;
    }
  }

  async function submitCallBooking() {
    if (!selectedCallSlot || !callPhone.value.trim()) return;
    callBookButton.disabled = true;
    callStatus.textContent = "Booking your call…";
    try {
      const response = await fetch(callBookUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          start: selectedCallSlot,
          phone: callPhone.value.trim(),
        }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "Could not book this time.");
      callStatus.textContent = result.message;
      callSlots.replaceChildren();
      callLaterButton.hidden = true;
      callModal.hidden = true;
      const callActions = content.querySelector(".lesson_player_call_actions");
      if (callActions) {
        callActions.replaceChildren();
        const booked = document.createElement("p");
        booked.className = "lesson_player_call_booked";
        booked.textContent =
          "Your call is booked. You can keep completing lessons; they will be added to your call.";
        callActions.append(booked);
      }
    } catch (error) {
      callStatus.textContent = error.message;
      callBookButton.disabled = false;
    }
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  async function loadLesson() {
    try {
      const response = await fetch(apiUrl, { credentials: "same-origin" });
      if (!response.ok) throw new Error(`Lesson could not be loaded (${response.status})`);
      const data = await response.json();
      if (!Array.isArray(data.rows) || data.rows.length === 0) {
        throw new Error("This lesson does not contain any steps yet.");
      }
      rows = data.rows;
      renderRow(0);
    } catch (error) {
      status.hidden = true;
      showError(error.message);
    }
  }

  continueButton.addEventListener("click", continueStep);
  checkpointYes.addEventListener("click", continueStep);
  checkpointNo.addEventListener("click", () => {
    const targetRowId = Number(checkpointNo.dataset.returnRowId);
    const targetIndex = rows.findIndex((row) => row.row_id === targetRowId);
    if (targetIndex < 0) {
      showError("The retry slide configured for this checkpoint could not be found.");
      return;
    }
    renderRow(targetIndex);
  });
  callLaterButton.addEventListener("click", () => loadCallSlots(true));
  callPhone.addEventListener("input", () => {
    callBookButton.disabled = !selectedCallSlot || !callPhone.value.trim();
  });
  callBookButton.addEventListener("click", submitCallBooking);
  document.getElementById("lesson_call_close").addEventListener("click", () => {
    callModal.hidden = true;
  });
  callModal.addEventListener("click", (event) => {
    if (event.target === callModal) callModal.hidden = true;
  });
  document.querySelector(".lesson_player_exit").addEventListener("click", clearScheduledWork);
  window.addEventListener("pagehide", clearScheduledWork, { once: true });
  loadLesson();
})();
