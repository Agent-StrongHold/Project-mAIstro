import { EmptyAsk } from "../primitives";
import {
  LYRIC_PART_KINDS,
  lyricPartKindLabel,
  nextLyricId,
  withLyricText,
  type LyricPartKind,
  type MusicVideoProject,
} from "./musicVideoProject";
import { widgetHasContent } from "./toolContent";
import { useState } from "react";

type Props = {
  readonly project: MusicVideoProject;
  readonly showParts: boolean;
  readonly showOrder: boolean;
  readonly onAskFill: () => void;
  readonly onProject: (next: MusicVideoProject) => void;
};

function nextLabel(project: MusicVideoProject, kind: LyricPartKind): string {
  const count = project.lyricParts.filter((part) => part.kind === kind).length + 1;
  const base = lyricPartKindLabel(kind);
  return count === 1 ? base : `${base} ${count}`;
}

export function LyricsPlanner({
  project,
  showParts,
  showOrder,
  onAskFill,
  onProject,
}: Props) {
  const [kind, setKind] = useState<LyricPartKind>("verse");

  const commit = (next: MusicVideoProject) => onProject(withLyricText(next));

  const addPart = () => {
    const id = nextLyricId(
      "lyric-part",
      project.lyricParts.map((part) => part.id),
    );
    const part = {
      id,
      kind,
      label: nextLabel(project, kind),
      text: "",
    };
    commit({
      ...project,
      lyricParts: [...project.lyricParts, part],
      lyricOrder: [
        ...project.lyricOrder,
        {
          id: nextLyricId(
            "lyric-cue",
            project.lyricOrder.map((cue) => cue.id),
          ),
          partId: id,
        },
      ],
    });
  };

  const moveCue = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= project.lyricOrder.length) return;
    const order = [...project.lyricOrder];
    const [cue] = order.splice(index, 1);
    if (!cue) return;
    order.splice(target, 0, cue);
    commit({ ...project, lyricOrder: order });
  };

  return (
    <div className="lyrics-planner">
      {showParts ? (
        <div className="primitive-field" aria-label="Parts">
          <span>Parts</span>
          <p className="hint">
            Add only the parts this song uses. Chorus, bridge, and hook are optional.
          </p>
          <div className="lyrics-add">
            <label>
              <span>New part kind</span>
              <select
                aria-label="New part kind"
                value={kind}
                onChange={(event) => setKind(event.target.value as LyricPartKind)}
              >
                {LYRIC_PART_KINDS.map((item) => (
                  <option key={item} value={item}>
                    {lyricPartKindLabel(item)}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="btn" onClick={addPart}>
              Add part
            </button>
          </div>
          {project.lyricParts.length === 0 ? (
            <p className="hint">No parts yet.</p>
          ) : (
            <ul className="lyrics-parts" aria-label="Parts">
              {project.lyricParts.map((part) => (
                <li key={part.id}>
                  <div className="lyrics-part-hd">
                    <b>{part.label}</b>
                    {part.tutorial ? <span className="tutorial-mark">Tutorial</span> : null}
                    <button
                      type="button"
                      className="btn"
                      onClick={() =>
                        commit({
                          ...project,
                          lyricParts: project.lyricParts.filter((row) => row.id !== part.id),
                          lyricOrder: project.lyricOrder.filter((cue) => cue.partId !== part.id),
                        })
                      }
                    >
                      Remove part
                    </button>
                  </div>
                  <textarea
                    className="primitive-long-text"
                    aria-label={`${part.label} part text`}
                    value={part.text}
                    rows={2}
                    onChange={(event) =>
                      commit({
                        ...project,
                        lyricParts: project.lyricParts.map((row) =>
                          row.id === part.id
                            ? { ...row, text: event.target.value, tutorial: false }
                            : row,
                        ),
                      })
                    }
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
      {showOrder ? (
        <div className="primitive-field">
          <span>Order</span>
          <ol className="lyrics-order" aria-label="Order">
            {project.lyricOrder.length === 0 ? (
              <li className="hint">No order yet.</li>
            ) : (
              project.lyricOrder.map((cue, index) => {
                const part = project.lyricParts.find((row) => row.id === cue.partId);
                const name = part?.label ?? "Missing part";
                return (
                  <li key={cue.id}>
                    <span>
                      {index + 1}. {name}
                    </span>
                    <span className="lyrics-order-acts">
                      <button type="button" className="btn" onClick={() => moveCue(index, -1)}>
                        Move up
                      </button>
                      <button type="button" className="btn" onClick={() => moveCue(index, 1)}>
                        Move down
                      </button>
                      <button
                        type="button"
                        className="btn"
                        onClick={() =>
                          commit({
                            ...project,
                            lyricOrder: [
                              ...project.lyricOrder.slice(0, index + 1),
                              {
                                id: nextLyricId(
                                  "lyric-cue",
                                  project.lyricOrder.map((row) => row.id),
                                ),
                                partId: cue.partId,
                              },
                              ...project.lyricOrder.slice(index + 1),
                            ],
                          })
                        }
                      >
                        Repeat {name}
                      </button>
                      <button
                        type="button"
                        className="btn"
                        onClick={() =>
                          commit({
                            ...project,
                            lyricOrder: project.lyricOrder.filter((row) => row.id !== cue.id),
                          })
                        }
                      >
                        Remove from order
                      </button>
                    </span>
                  </li>
                );
              })
            )}
          </ol>
        </div>
      ) : null}
      {!widgetHasContent("lyrics", project) ? <EmptyAsk onAsk={onAskFill} /> : null}
    </div>
  );
}
