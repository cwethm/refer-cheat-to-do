<?php
declare(strict_types=1);

namespace App\Share;

use Cake\Http\Client;
use Cake\Http\Client\Request;
use Cake\Http\Client\Response;
use SimpleXMLElement;
use Throwable;

/**
 * Job writes over WebDAV. The password is held only on the server and never put in a message.
 */
class WebDavShareSink implements ShareSink
{
    private const MAX_LISTING_BYTES = 8388608;
    private const PROPFIND_BODY = '<?xml version="1.0" encoding="utf-8"?>'
        . '<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>';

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
    public function listJobs(): array
    {
        $response = $this->send('PROPFIND', $this->url('jobs/'), self::PROPFIND_BODY, [
            'Depth' => '1',
            'Content-Type' => 'application/xml; charset=utf-8',
        ]);
        if ($response->getStatusCode() !== 207) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $body = $response->getStringBody();
        if (strlen($body) > self::MAX_LISTING_BYTES || stripos($body, '<!ENTITY') !== false) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $previous = libxml_use_internal_errors(true);
        $xml = simplexml_load_string($body, SimpleXMLElement::class, LIBXML_NONET);
        libxml_clear_errors();
        libxml_use_internal_errors($previous);
        if ($xml === false) {
            throw new ShareUnavailableException('The share is unavailable.');
        }

        $names = [];
        foreach ($xml->children('DAV:') as $entry) {
            $href = (string)$entry->children('DAV:')->href;
            if ($href === '' || str_ends_with($href, '/')) {
                continue;
            }
            $names[] = rawurldecode(basename((string)parse_url($href, PHP_URL_PATH)));
        }

        return $names;
    }

    /**
     * @inheritDoc
     */
    public function createJob(string $name, string $contents): bool
    {
        if (preg_match('/^j-\d{4,}\.md$/', $name) !== 1) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
        $response = $this->send('PUT', $this->url('jobs/' . $name), $contents, [
            'Content-Type' => 'text/markdown; charset=utf-8',
            'If-None-Match' => '*',
        ]);

        // Only 201 proves a new file was made; 204 would mean an existing one was overwritten.
        return match ($response->getStatusCode()) {
            201 => true,
            412 => false,
            default => throw new ShareUnavailableException('The share is unavailable.'),
        };
    }

    /**
     * @param string $method HTTP method.
     * @param string $url Full URL.
     * @param string $body Request body.
     * @param array<non-empty-string, non-empty-string> $headers Extra headers.
     */
    private function send(string $method, string $url, string $body, array $headers): Response
    {
        $headers['Authorization'] = 'Basic ' . base64_encode($this->user . ':' . $this->password);

        try {
            return $this->client->send(new Request($url, $method, $headers, $body), [
                'timeout' => 10,
                'redirect' => false,
            ]);
        } catch (Throwable) {
            throw new ShareUnavailableException('The share is unavailable.');
        }
    }

    /**
     * @param string $path Share-relative path.
     */
    private function url(string $path): string
    {
        $segments = array_filter(
            array_merge(explode('/', trim($this->root, '/')), explode('/', $path)),
            static fn(string $segment): bool => $segment !== '',
        );
        $url = rtrim($this->baseUrl, '/') . '/' . implode('/', array_map('rawurlencode', $segments));

        return str_ends_with($path, '/') ? $url . '/' : $url;
    }
}
