<?php
declare(strict_types=1);

namespace App\Share;

use Cake\Http\Client;
use Throwable;

/**
 * Read-only WebDAV access to the share. The password is held only on the server.
 */
class WebDavShareSource implements ShareSource
{
    /**
     * @param \Cake\Http\Client $client HTTP client.
     * @param string $baseUrl WebDAV base URL.
     * @param string $user Account name.
     * @param string $password App password.
     * @param string $root Share root folder.
     */
    public function __construct(
        private Client $client,
        private string $baseUrl,
        private string $user,
        private string $password,
        private string $root,
    ) {
    }

    /**
     * @inheritDoc
     */
    public function read(string $path): ?string
    {
        $segments = array_filter(
            array_merge(explode('/', trim($this->root, '/')), explode('/', $path)),
            static fn(string $segment): bool => $segment !== '',
        );
        $url = rtrim($this->baseUrl, '/') . '/' . implode('/', array_map('rawurlencode', $segments));

        try {
            $response = $this->client->get($url, [], [
                'auth' => ['username' => $this->user, 'password' => $this->password],
                'timeout' => 10,
                'redirect' => false,
            ]);
        } catch (Throwable) {
            throw new ShareUnavailableException('The share is unavailable.');
        }

        $status = $response->getStatusCode();
        if ($status === 404) {
            return null;
        }
        if ($status !== 200) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $body = $response->getStringBody();
        if (strlen($body) > self::MAX_BYTES) {
            throw new ShareUnavailableException('The share returned a file that is too large.');
        }

        return $body;
    }
}
