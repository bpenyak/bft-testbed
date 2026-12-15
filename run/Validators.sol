// SPDX-License-Identifier: MIT
// QBFT validator set for E7 (actuation A1): Besu reads getValidators() at every block.
// Storage layout is fixed by run/contract.py (genesis alloc): slot 0 validators, slot 1 admin.
pragma solidity 0.8.19;

contract Validators {
    address[] private validators;
    address public admin;

    function getValidators() external view returns (address[] memory) {
        return validators;
    }

    function setValidators(address[] calldata v) external {
        require(msg.sender == admin, "admin only");
        require(v.length > 0, "empty set");
        validators = v;
    }
}
