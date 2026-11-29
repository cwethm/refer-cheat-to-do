<?php
declare(strict_types=1);

namespace App\Share;

use Cake\Http\Client;
use Cake\Http\Exception\BadRequestException;
use Cake\Http\Exception\ConflictException;
use Cake\Http\Exception\NotFoundException;
use Closure;
use DateTimeImmutable;
use DateTimeZone;

/**
 * Turns an owner action into a new job file. The front matter is built here from validated values only;
 * user text goes into the file body and never into YAML.
 */
class ShareJobService
{
    public const MAX_ATTEMPTS = 5;
    public const NOTE_LIMIT = 2000;
    public const PROMPT_LIMIT = 4000;
    private const KINDS = ['apply', 'reject', 'edit', 'prompt'];
    private const ACTIONS = ['set_status', 'append_note'];
    private const STATUSES = [
        'task' => ['open', 'doing', 'done', 'dropped'],
        'thread' => ['active', 'parked', 'closed'],
    ];
    private const TARGET_PATTERNS = [
        'apply' => '/^p-\d{4,}$/',
        'reject' => '/^p-\d{4,}$/',
        'edit' => '/^(?:t|th)-\d{4,}$/',
        'prompt' => '/^th-\d{4,}$/',
    ];

    private Closure $clock;

    /**
     * @param \App\Share\ShareService $share Reads the index the targets are checked against.
     * @param \App\Share\ShareSink $sink Where the job file is created.
     * @param \Closure|null $clock Returns the current time; defaults to now.
     */
    public function __construct(
        private ShareService $share,
        private ShareSink $sink,
        ?Closure $clock = null,
    ) {
        $this->clock = $clock ?? static fn(): DateTimeImmutable => new DateTimeImmutable('now');
    }

    /**
     * Build from the `Share` configuration.
     */
    public static function fromConfig(?Client $client = null): self
    {
        $webDav = ShareService::webDavSettings();
        if ($webDav === null) {
            return new self(ShareService::fromConfig(), new LocalShareSink(ShareService::localPath()));
        }
        $client ??= new Client();

        return new self(
            ShareService::fromConfig($client),
            new WebDavShareSink($client, $webDav['base_url'], $webDav['user'], $webDav['password'], $webDav['root']),
        );
    }

    /**
     * Validate a request and queue it as a job.
     *
     * @param mixed $request Decoded JSON body.
     * @return array{id: string, kind: string, status: string}
     * @throws \Cake\Http\Exception\BadRequestException When the body is malformed.
     * @throws \Cake\Http\Exception\NotFoundException When the target is not in the index.
     * @throws \Cake\Http\Exception\ConflictException When the proposal is no longer pending.
     * @throws \App\Share\ShareUnavailableException When the share cannot take the job.
     */
    public function create(mixed $request): array
    {
        if (!is_array($request) || ($request !== [] && array_is_list($request))) {
            throw new BadRequestException('The body must be a JSON object.');
        }
        $kind = $this->string($request, 'kind');
        if (!in_array($kind, self::KINDS, true)) {
            throw new BadRequestException('The field "kind" must be one of: ' . implode(', ', self::KINDS) . '.');
        }
        $target = $this->string($request, 'target');
        if (preg_match(self::TARGET_PATTERNS[$kind], $target) !== 1) {
            throw new BadRequestException('The field "target" is not a valid id for this kind.');
        }

        $fields = ['kind' => $kind, 'target' => $target];
        $text = null;
        if ($kind === 'edit') {
            $action = $this->string($request, 'action');
            if (!in_array($action, self::ACTIONS, true)) {
                throw new BadRequestException(
                    'The field "action" must be one of: ' . implode(', ', self::ACTIONS) . '.',
                );
            }
            $fields['action'] = $action;
            $allowed = $action === 'set_status'
                ? ['kind', 'target', 'action', 'from', 'to']
                : ['kind', 'target', 'action', 'text'];
        } else {
            $allowed = in_array($kind, ['apply', 'reject'], true)
                ? ['kind', 'target']
                : ['kind', 'target', 'text'];
        }
        $this->assertOnlyFields($request, $allowed);

        if (($fields['action'] ?? null) === 'set_status') {
            $statuses = self::STATUSES[str_starts_with($target, 'th-') ? 'thread' : 'task'];
            $fields['from'] = $this->status($request, 'from', $statuses);
            $fields['to'] = $this->status($request, 'to', $statuses);
            if ($fields['from'] === $fields['to']) {
                throw new BadRequestException('The fields "from" and "to" must differ.');
            }
        }
        if (in_array('text', $allowed, true)) {
            $text = $this->text($request, $kind === 'prompt' ? self::PROMPT_LIMIT : self::NOTE_LIMIT);
        }

        $index = $this->share->index();
        $entry = $this->findTarget($index, $kind, $target);
        if (in_array($kind, ['apply', 'reject'], true) && ($entry['status'] ?? null) !== 'pending') {
            throw new ConflictException('The proposal is no longer pending.');
        }

        return $this->write($index, $fields, $text);
    }

    /**
     * Allocate the next id and create the file, trying the following id when another writer took one.
     *
     * @param array<string, mixed> $index The share index.
     * @param array<string, string> $fields Validated front matter fields.
     * @param string|null $text Sanitised body text.
     * @return array{id: string, kind: string, status: string}
     */
    private function write(array $index, array $fields, ?string $text): array
    {
        $next = $this->highestJobNumber($index) + 1;
        for ($attempt = 0; $attempt < self::MAX_ATTEMPTS; $attempt++, $next++) {
            $number = sprintf('%04d', $next);
            $id = 'j-' . $number;
            if ($this->sink->createJob($id . '.md', $this->render($id, $number, $fields, $text))) {
                return ['id' => $id, 'kind' => $fields['kind'], 'status' => 'queued'];
            }
        }

        throw new ShareUnavailableException('The share is busy, try again.');
    }

    /**
     * @param string $id Job id.
     * @param string $number Digits shared by the job and its prompt id.
     * @param array<string, string> $fields Validated front matter fields.
     * @param string|null $text Sanitised body text.
     */
    private function render(string $id, string $number, array $fields, ?string $text): string
    {
        $now = ($this->clock)()->setTimezone(new DateTimeZone('UTC'))->format('Y-m-d\TH:i:s\Z');
        $front = [
            'schema' => '1',
            'type' => 'job',
            'id' => $id,
            'kind' => $fields['kind'],
            'target' => $fields['target'],
        ];
        foreach (['action', 'from', 'to'] as $key) {
            if (isset($fields[$key])) {
                $front[$key] = $fields[$key];
            }
        }
        if ($fields['kind'] === 'prompt') {
            $front['prompt'] = 'q-' . $number;
        }
        $front += [
            'status' => 'queued',
            'created' => $now,
            'updated' => $now,
            'lease_until' => 'null',
            'attempts' => '0',
            'by' => 'owner',
        ];

        $lines = ['---'];
        foreach ($front as $key => $value) {
            $lines[] = $key . ': ' . $value;
        }
        $lines[] = '---';

        return implode("\n", $lines) . "\n" . ($text === null ? '' : $text . "\n");
    }

    /**
     * Highest job number among the files in `jobs/` and the indexed jobs; a slug after the number is ignored.
     *
     * @param array<string, mixed> $index The share index.
     */
    private function highestJobNumber(array $index): int
    {
        $highest = 0;
        $names = $this->sink->listJobs();
        foreach ($index['jobs'] as $job) {
            if (is_array($job) && is_string($job['id'] ?? null)) {
                $names[] = $job['id'];
            }
        }
        foreach ($names as $name) {
            if (preg_match('/^j-(\d{4,})(?:[-.]|$)/', $name, $matches) === 1) {
                $highest = max($highest, (int)$matches[1]);
            }
        }

        return $highest;
    }

    /**
     * @param array<string, mixed> $index The share index.
     * @return array<string, mixed>
     */
    private function findTarget(array $index, string $kind, string $target): array
    {
        $list = match (true) {
            in_array($kind, ['apply', 'reject'], true) => 'proposals',
            str_starts_with($target, 'th-') => 'threads',
            default => 'tasks',
        };
        foreach ($index[$list] as $entry) {
            if (is_array($entry) && ($entry['id'] ?? null) === $target) {
                return $entry;
            }
        }

        throw new NotFoundException('The target was not found.');
    }

    /**
     * @param array<mixed> $request Request body.
     * @param list<string> $allowed Fields this request may carry.
     */
    private function assertOnlyFields(array $request, array $allowed): void
    {
        foreach (array_keys($request) as $field) {
            if (!in_array($field, $allowed, true)) {
                $name = is_string($field) && preg_match('/^[A-Za-z0-9_]{1,40}$/', $field) === 1 ? $field : '?';

                throw new BadRequestException('The field "' . $name . '" is not allowed here.');
            }
        }
        foreach ($allowed as $field) {
            if (!array_key_exists($field, $request)) {
                throw new BadRequestException('The field "' . $field . '" is required.');
            }
        }
    }

    /**
     * @param array<mixed> $request Request body.
     * @param string $field Field name.
     */
    private function string(array $request, string $field): string
    {
        $value = $request[$field] ?? null;
        if (!is_string($value)) {
            throw new BadRequestException('The field "' . $field . '" is required and must be a string.');
        }

        return $value;
    }

    /**
     * @param array<mixed> $request Request body.
     * @param string $field Field name.
     * @param list<string> $statuses Statuses valid for the target.
     */
    private function status(array $request, string $field, array $statuses): string
    {
        $value = $this->string($request, $field);
        if (!in_array($value, $statuses, true)) {
            throw new BadRequestException(
                'The field "' . $field . '" must be one of: ' . implode(', ', $statuses) . '.',
            );
        }

        return $value;
    }

    /**
     * Trimmed text without NUL or control characters other than newline and tab, with newlines normalised.
     *
     * @param array<mixed> $request Request body.
     * @param int $limit Longest accepted text, in characters.
     */
    private function text(array $request, int $limit): string
    {
        $raw = $this->string($request, 'text');
        if (preg_match('//u', $raw) !== 1) {
            throw new BadRequestException('The field "text" must be valid UTF-8.');
        }
        $text = str_replace(["\r\n", "\r"], "\n", $raw);
        $text = (string)preg_replace('/[^\P{Cc}\n\t]/u', '', $text);
        $text = (string)preg_replace('/\A\s+|\s+\z/u', '', $text);
        if ($text === '') {
            throw new BadRequestException('The field "text" is required.');
        }
        if (mb_strlen($text, 'UTF-8') > $limit) {
            throw new BadRequestException('The field "text" must be at most ' . $limit . ' characters.');
        }

        return $text;
    }
}
