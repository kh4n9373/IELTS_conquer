import { useI18n } from '../../lib/i18n';

export type ChatChannelKind = 'general' | 'ai';

export function ChatPlaceholderTab({ channel }: { channel: ChatChannelKind }) {
  const { t } = useI18n();
  const isAi = channel === 'ai';

  return (
    <div className="ch-chat-wrap">
      <div className="ch-chan-bar">
        <span className="ch-chan-desc">
          {isAi ? t.classes.chatAiDesc : t.classes.chatGeneralDesc}
        </span>
      </div>

      <div className="ch-chat-center">
        <div className="ch-chat-card">
          <h3>{isAi ? t.classes.channelAi : `# ${t.classes.channelGeneral}`}</h3>
          <p>{t.classes.chatComingBody}</p>
        </div>
      </div>

      <div className="ch-composer-wrap">
        <div className="ch-composer-box">
          <input
            type="text"
            disabled
            placeholder={t.classes.chatComposerPlaceholder}
            aria-label={t.classes.chatComposerPlaceholder}
          />
        </div>
      </div>
    </div>
  );
}
