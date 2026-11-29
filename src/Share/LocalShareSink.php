<?php
declare(strict_types=1);

namespace App\Share;

/**
 * Job writes into a local folder; for tests and the sample share.
 */
class LocalShareSink implements ShareSink
{
    private string $jobs;

    /**
     * @param string $root Folder holding the share.
     */
    public function __construct(string $root)
    {
        $real = realpath($root . '/jobs');
        if ($real === false || !is_dir($real)) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $this->jobs = $real;
    }

    /**
     * @inheritDoc
     */
    public function listJobs(): array
    {
        $names = scandir($this->jobs);
        if ($names === false) {
            throw new ShareUnavailableException('The share is unavailable.');
        }

        return array_values(array_filter(
            $names,
            static fn(string $name): bool => $name !== '.' && $name !== '..',
        ));
    }

    /**
     * @inheritDoc
     */
    public function createJob(string $name, string $contents): bool
    {
        if (preg_match('/^j-\d{4,}\.md$/', $name) !== 1) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $path = $this->jobs . '/' . $name;
        if (file_exists($path)) {
            return false;
        }

        // Mode "x" fails when another writer created the file after the check above.
        set_error_handler(static fn(): bool => true);
        try {
            $handle = fopen($path, 'x');
        } finally {
            restore_error_handler();
        }
        if ($handle === false) {
            if (file_exists($path)) {
                return false;
            }

            throw new ShareUnavailableException('The share is unavailable.');
        }
        $written = fwrite($handle, $contents);
        fclose($handle);
        if ($written !== strlen($contents)) {
            unlink($path);

            throw new ShareUnavailableException('The share is unavailable.');
        }

        return true;
    }
}
