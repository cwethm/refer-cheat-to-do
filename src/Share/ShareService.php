<?php
declare(strict_types=1);

namespace App\Share;

use Cake\Core\Configure;
use Cake\Http\Client;
use Cake\Http\Exception\NotFoundException;

/**
 * Read-only view of the share: the derived index and single records by id.
 */
class ShareService
{
    public const ID_PATTERN = '/^(th|t|j|p)-\d{4,}$/';
    private const RECORD_FOLDERS = ['tasks/', 'threads/', 'proposals/'];
    private const LISTS = ['tasks', 'threads', 'jobs', 'proposals'];
    private const FRONT_MATTER = '/\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\z)/s';

    /**
     * @param \App\Share\ShareSource $source Where share files are read from.
     */
    public function __construct(private ShareSource $source)
    {
    }

    /**
     * Build from the `Share` configuration.
     */
    public static function fromConfig(?Client $client = null): self
    {
        $config = (array)Configure::read('Share');
        if (($config['source'] ?? 'local') === 'webdav') {
            $passwordFile = (string)($config['password_file'] ?? '');
            $password = $passwordFile !== '' && is_readable($passwordFile)
                ? file_get_contents($passwordFile)
                : false;
            if ($password === false || (string)($config['webdav_base_url'] ?? '') === '') {
                throw new ShareUnavailableException('The share is not configured.');
            }

            return new self(new WebDavShareSource(
                $client ?? new Client(),
                (string)$config['webdav_base_url'],
                (string)($config['webdav_user'] ?? ''),
                trim($password),
                (string)($config['webdav_root'] ?? ''),
            ));
        }

        return new self(new LocalShareSource((string)($config['local_path'] ?? '')));
    }

    /**
     * @return array<string, mixed>
     */
    public function index(): array
    {
        $raw = $this->source->read('index.json');
        if ($raw === null) {
            throw new ShareUnavailableException('The index is not ready.');
        }
        $index = json_decode($raw, true);
        if (!is_array($index) || ($index['schema'] ?? null) !== 1) {
            throw new ShareUnavailableException('The index is not ready.');
        }
        foreach (self::LISTS as $list) {
            if (!isset($index[$list]) || !is_array($index[$list])) {
                $index[$list] = [];
            }
        }

        return $index;
    }

    /**
     * Return one record: its index entry, markdown body and whether the file changed since indexing.
     *
     * @return array<string, mixed>
     */
    public function record(string $id): array
    {
        if (preg_match(self::ID_PATTERN, $id) !== 1) {
            throw new NotFoundException('Record not found.');
        }
        $entry = null;
        foreach (self::LISTS as $list) {
            foreach ($this->index()[$list] as $candidate) {
                if (is_array($candidate) && ($candidate['id'] ?? null) === $id) {
                    $entry = $candidate;
                    break 2;
                }
            }
        }
        $path = is_array($entry) ? ($entry['path'] ?? null) : null;
        if (!is_string($path) || !$this->isAllowedPath($path)) {
            throw new NotFoundException('Record not found.');
        }
        $raw = $this->source->read($path);
        if ($raw === null) {
            throw new NotFoundException('Record not found.');
        }

        $etag = 'sha256:' . hash('sha256', $raw);
        $body = preg_replace(self::FRONT_MATTER, '', $raw, 1);

        return [
            'record' => $entry,
            'body' => is_string($body) ? $body : $raw,
            'etag' => $etag,
            'stale' => isset($entry['etag']) && $entry['etag'] !== $etag,
        ];
    }

    /**
     * Only task, thread and proposal Markdown files, never a path that climbs out.
     *
     * @param string $path Path from the index.
     * @return bool
     */
    private function isAllowedPath(string $path): bool
    {
        if (str_contains($path, '..') || str_contains($path, '\\') || !str_ends_with($path, '.md')) {
            return false;
        }
        foreach (self::RECORD_FOLDERS as $folder) {
            if (str_starts_with($path, $folder)) {
                return true;
            }
        }

        return false;
    }
}
